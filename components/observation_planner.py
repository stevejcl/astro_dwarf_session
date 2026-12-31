
"""Beginner-friendly astronomical observation recommendations."""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from nicegui import ui, run

from components.i18n import get_language, t
from components.target_selector import TARGETS
from components.astronomy_catalogue import (
    load_ads_catalogue, normalize_id, search_catalogue,
)
from components.target_thumbnails import (
    target_thumbnail,
    target_credit,
    registered_target_image_key,
)
from components.astronomy_visibility import evaluate_catalogue
from components.target_visibility import chosen_spots, spots_of_site
from components.astronomy_moon import assess_window
from components.astronomy_chart import render_altitude_chart


from site_registry import list_site_entries


LABELS = {
    "en": {
        "title": "What can I photograph tonight?",
        "help": "Choose where and when you want to photograph.",
        "site": "Observation site",
        "date": "Observation night",
        "find": "Find suitable objects",
        "today": "Tonight",
        "good": "Good visibility",
        "limited": "Limited visibility",
        "unavailable": "No suitable time slot",
        "window": "Recommended time window",
        "peak": "Highest point in the recommended window",
        "duration": "Available minutes",
        "regular": "Plan regular capture",
        "mosaic": "Plan mosaic",
        "missing": "Create an observation site under Sites first.",
        "select_site": "Please select an observation site.",
        "sites": "Open Sites",
        "error": "Could not calculate visibility",
        "details": "Times are shown in the observation site's timezone.",
        "warning": "Clouds, artificial light pollution, filters and obstacles are not included. Moonlight impact is an estimate.",
        "warning_spot": "The horizon of the spot is taken into account. Clouds, artificial light pollution and filters are not. Moonlight impact is an estimate.",
        "mosaic_hint": "The mosaic planner calculates its own tile schedule.",
        "summary": "Recommended objects",
        "none": "No qualifying window for the selected night.",
    },
    "nl": {
        "title": "Wat kan ik vannacht fotograferen?",
        "help": "Kies waar en wanneer je wilt fotograferen.",
        "site": "Observatielocatie",
        "date": "Observatienacht",
        "find": "Zoek geschikte objecten",
        "today": "Vannacht",
        "good": "Goed zichtbaar",
        "limited": "Beperkt zichtbaar",
        "unavailable": "Geen geschikt tijdslot",
        "window": "Aanbevolen opnametijd",
        "peak": "Hoogste punt binnen dit tijdslot",
        "duration": "Beschikbare minuten",
        "regular": "Gewone opname plannen",
        "mosaic": "Mozaïek plannen",
        "missing": "Maak eerst een observatielocatie aan onder Sites.",
        "select_site": "Selecteer een observatielocatie.",
        "sites": "Sites openen",
        "error": "Zichtbaarheid kon niet worden berekend",
        "details": "Alle tijden staan in de tijdzone van de observatielocatie.",
        "warning": "Bewolking, kunstmatige lichtvervuiling, filters en obstakels worden niet meegenomen. De invloed van maanlicht is een schatting.",
        "warning_spot": "De horizon van de plek wordt meegenomen. Bewolking, kunstmatige lichtvervuiling en filters niet. De invloed van maanlicht is een schatting.",
        "mosaic_hint": "De mozaïekplanner berekent zelf de planning per opname.",
        "summary": "Aanbevolen objecten",
        "none": "Geen geschikt tijdslot voor de gekozen nacht.",
    },
    "fr": {
        "title": "Que puis-je photographier cette nuit ?",
        "help": "Choisissez le lieu et la nuit d'observation.",
        "site": "Site d'observation",
        "date": "Nuit d'observation",
        "find": "Trouver les objets visibles",
        "today": "Cette nuit",
        "good": "Bonne visibilité",
        "limited": "Visibilité limitée",
        "unavailable": "Aucun créneau adapté",
        "window": "Créneau recommandé",
        "peak": "Altitude maximale dans ce créneau",
        "duration": "Minutes disponibles",
        "regular": "Planifier une capture",
        "mosaic": "Planifier une mosaïque",
        "missing": "Créez d'abord un site d'observation.",
        "select_site": "Choisissez un site d'observation.",
        "sites": "Ouvrir les sites",
        "error": "Calcul de visibilité impossible",
        "details": "Les heures utilisent le fuseau du site.",
        "warning": "Nuages, pollution lumineuse artificielle, filtres et obstacles ne sont pas inclus. Influence lunaire estimée.",
        "warning_spot": "L'horizon du spot est pris en compte. Nuages, pollution lumineuse artificielle et filtres ne sont pas inclus. Influence lunaire estimée.",
        "mosaic_hint": "Le planificateur de mosaïque calcule ses propres créneaux.",
        "summary": "Objets recommandés",
        "none": "Aucun créneau adapté pour cette nuit.",
    },
}



MOON_LABELS = {
    "en": {
        "title": "Moonlight assessment",
        "illumination": "Moon illumination",
        "phase": "Moon phase",
        "separation": "Minimum separation",
        "altitude": "Maximum Moon altitude",
        "low": "Low moonlight impact",
        "moderate": "Moderate moonlight impact",
        "high": "High moonlight impact",
        "below": "Moon below the horizon throughout this window",
        "estimate": "Estimated maximum impact during the capture window.",
        "error": "Moonlight assessment unavailable",
        "new": "New Moon",
        "waxing_crescent": "Waxing crescent",
        "first_quarter": "First quarter",
        "waxing_gibbous": "Waxing gibbous",
        "full": "Full Moon",
        "waning_gibbous": "Waning gibbous",
        "last_quarter": "Last quarter",
        "waning_crescent": "Waning crescent",
    },

    "nl": {
        "title": "Beoordeling maanlicht",
        "illumination": "Verlichting maan",
        "phase": "Maanfase",
        "separation": "Minimale hoekafstand",
        "altitude": "Maximale maanhoogte",
        "low": "Lage invloed maanlicht",
        "moderate": "Matige invloed maanlicht",
        "high": "Hoge invloed maanlicht",
        "below": "De maan blijft dit volledige tijdslot onder de horizon",
        "estimate": "Geschatte maximale invloed tijdens het opnametijdslot.",
        "error": "Beoordeling maanlicht niet beschikbaar",
        "new": "Nieuwe maan",
        "waxing_crescent": "Wassende sikkel",
        "first_quarter": "Eerste kwartier",
        "waxing_gibbous": "Wassende maan",
        "full": "Volle maan",
        "waning_gibbous": "Afnemende maan",
        "last_quarter": "Laatste kwartier",
        "waning_crescent": "Afnemende sikkel",
    },

    "fr": {
        "title": "Évaluation de la lumière lunaire",
        "illumination": "Illumination lunaire",
        "phase": "Phase lunaire",
        "separation": "Séparation minimale",
        "altitude": "Altitude lunaire maximale",
        "low": "Faible influence lunaire",
        "moderate": "Influence lunaire modérée",
        "high": "Forte influence lunaire",
        "below": "La Lune reste sous l'horizon pendant tout ce créneau",
        "estimate": "Influence maximale estimée pendant le créneau.",
        "error": "Évaluation lunaire indisponible",
        "new": "Nouvelle Lune",
        "waxing_crescent": "Premier croissant",
        "first_quarter": "Premier quartier",
        "waxing_gibbous": "Gibbeuse croissante",
        "full": "Pleine Lune",
        "waning_gibbous": "Gibbeuse décroissante",
        "last_quarter": "Dernier quartier",
        "waning_crescent": "Dernier croissant",
    },
}


def evaluate_with_moon(
    catalogue,
    latitude,
    longitude,
    observing_date,
    timezone_name,
):

    rows = evaluate_catalogue(
        catalogue,
        latitude,
        longitude,
        observing_date,
        timezone_name,
    )

    return assess_observation_rows(rows, latitude, longitude)


def assess_observation_rows(rows, latitude, longitude):
    rows = [dict(row) for row in rows]
    for row in rows:

        best = row.get("best")

        row["moon"] = None
        row["moon_error"] = False

        if not best:
            continue

        entry = row["target"]

        try:

            row["moon"] = assess_window(
                float(entry["ra"]),
                float(entry["dec"]),
                latitude,
                longitude,
                best["start"],
                best["end"],
            )

        except (
            ValueError,
            TypeError,
            OverflowError,
        ):

            # Never misrepresent an unavailable assessment
            # as favourable Moon conditions.

            row["moon_error"] = True

    return rows


def moon_phase_svg(phase_angle):

    import math

    # Schematic phase orientation, not the actual
    # orientation of the Moon at the observation site.

    angle = math.radians(
        phase_angle % 360
    )

    waxing = phase_angle % 360 <= 180

    radius = 25
    rx = abs(math.cos(angle)) * radius

    if waxing:

        outer_sweep = 1

        inner_sweep = (
            0 if math.cos(angle) >= 0 else 1
        )

    else:

        outer_sweep = 0

        inner_sweep = (
            1 if math.cos(angle) >= 0 else 0
        )

    path = (
        f"M 30 5 "
        f"A 25 25 0 0 {outer_sweep} 30 55 "
        f"A {rx:.4f} 25 0 0 {inner_sweep} 30 5 Z"
    )

    if phase_angle % 360 < 0.01:

        illuminated = ""

    elif abs(
        phase_angle % 360 - 180
    ) < 0.01:

        illuminated = (
            '<circle cx="30" cy="30" r="25" '
            'style="fill:var(--ads-moon-light)"/>'
        )

    else:

        illuminated = (
            f'<path d="{path}" '
            'style="fill:var(--ads-moon-light)"/>'
        )

    return (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="0 0 60 60" '
        'width="44" height="44" '
        'aria-hidden="true">'
        '<circle cx="30" cy="30" r="25" '
        'style="fill:var(--ads-moon-dark);stroke:var(--ads-moon-edge)"/>'
        + illuminated
        + '</svg>'
    )


def render_moon_assessment(
    result,
    language,
):

    labels = MOON_LABELS.get(
        language,
        MOON_LABELS["en"],
    )

    data = result.get("moon")

    if not data:

        if result.get("moon_error"):

            ui.label(
                labels["error"]
            ).classes("ads-moon-error")

        return

    impact = data["impact"]

    with ui.element("div").classes(
        f"ads-moon-assessment is-{impact}"
    ):

        ui.label(
            labels["title"]
        ).classes("ads-moon-title")

        with ui.row().classes(
            "ads-moon-phase-row w-full items-center"
        ):

            ui.html(
                moon_phase_svg(
                    data["phase_angle"]
                ),
                sanitize=False,
            ).classes("ads-moon-icon")

            with ui.column().classes(
                "ads-moon-phase-info gap-1"
            ):

                ui.label(
                    labels["illumination"]
                ).classes("ads-moon-caption")

                ui.label(
                    f'{data["illumination"]:.0f}%'
                ).classes("ads-moon-illumination")

                ui.label(
                    labels[data["phase"]]
                ).classes("ads-moon-caption")

        with ui.element("div").classes(
            "ads-moon-metrics"
        ):

            ui.label(
                labels["separation"]
            ).classes("ads-moon-caption")

            ui.label(
                f'{data["min_separation"]:.0f} deg'
            ).classes("ads-moon-value")

            ui.label(
                labels["altitude"]
            ).classes("ads-moon-caption")

            ui.label(
                f'{data["max_altitude"]:.0f} deg'
            ).classes("ads-moon-value")

        icons = {
            "low": "check_circle",
            "moderate": "info",
            "high": "warning",
        }

        with ui.row().classes(
            "ads-moon-status w-full items-center gap-2"
        ):

            ui.icon(icons[impact])

            ui.label(
                labels[impact]
            ).classes("ads-moon-status-text")

        ui.label(
            labels["estimate"]
        ).classes("ads-moon-caption")

        if not data["above_horizon"]:

            ui.label(
                labels["below"]
            ).classes("ads-moon-caption")



OPTIMAL_LABELS = {
    "en": {
        "timeline": "Moonlight timeline",
        "low": "Low",
        "moderate": "Moderate",
        "high": "High",
        "optimal": "Optimal capture window",
        "available": "Available with low moonlight impact",
        "full": "The full visibility window is optimal for moonlight.",
        "none": "No continuous low-impact window of at least 30 minutes.",
        "regular": "Plan optimal capture",
        "mosaic": "Plan optimal mosaic",
        "moon_free": "Moon below the horizon at all sampled times.",
        "estimate": "Based on five-minute samples and estimated lunar impact.",
        "full_regular": "Plan regular capture - full window",
        "full_mosaic": "Plan mosaic - full window",
    },

    "nl": {
        "timeline": "Tijdlijn maanlicht",
        "low": "Laag",
        "moderate": "Matig",
        "high": "Hoog",
        "optimal": "Optimale opnameperiode",
        "available": "Beschikbaar met lage invloed van maanlicht",
        "full": "Het volledige zichtbaarheidstijdslot is gunstig qua maanlicht.",
        "none": "Geen aaneengesloten periode van minstens 30 minuten met lage invloed.",
        "regular": "Optimale opname plannen",
        "mosaic": "Optimaal mozaïek plannen",
        "moon_free": "De maan staat op alle meetmomenten onder de horizon.",
        "estimate": "Gebaseerd op vijfminutenmetingen en geschatte invloed van maanlicht.",
        "full_regular": "Gewone opname - volledig tijdslot",
        "full_mosaic": "Mozaïek - volledig tijdslot",
    },

    "fr": {
        "timeline": "Chronologie lunaire",
        "low": "Faible",
        "moderate": "Modérée",
        "high": "Forte",
        "optimal": "Créneau de capture optimal",
        "available": "Disponible avec une faible influence lunaire",
        "full": "Tout le créneau de visibilité est favorable.",
        "none": "Aucun créneau continu de 30 minutes avec une faible influence.",
        "regular": "Planifier la capture optimale",
        "mosaic": "Planifier la mosaïque optimale",
        "moon_free": "La Lune est sous l'horizon à chaque mesure.",
        "estimate": "Estimation basée sur des mesures toutes les cinq minutes.",
        "full_regular": "Capture normale - créneau complet",
        "full_mosaic": "Mosaïque - créneau complet",
    },
}


def optimal_duration(minutes):

    hours, minutes = divmod(
        int(minutes),
        60,
    )

    if hours:
        return f"{hours}h {minutes:02d}m"

    return f"{minutes}m"


def optimal_timestamp(moment, zone):

    return moment.astimezone(zone).strftime(
        "%d/%m/%Y %H:%M %Z"
    )


def make_optimal_result(result):
    """Create an independent navigation result.

    Never overwrite the original visibility window.
    """

    moon = result.get("moon") or {}
    optimal = moon.get("optimal")

    if not optimal:
        return None

    original = result.get("best")

    if not original:
        return None

    if not (
        original["start"]
        <= optimal["start"]
        < optimal["end"]
        <= original["end"]
    ):
        raise ValueError(
            "Optimal window outside visibility window"
        )

    return {
        **result,
        "best": {
            "start": optimal["start"],
            "end": optimal["end"],
            "minutes": optimal["minutes"],
        },
    }


def render_moon_timeline(
    data,
    labels,
    zone,
):

    segments = data.get("timeline") or []

    if not segments:
        return

    start = data["window_start"]
    end = data["window_end"]

    total_seconds = (
        end - start
    ).total_seconds()

    if total_seconds <= 0:
        return

    colors = {
        "low": "var(--ads-good-fill)",
        "moderate": "var(--ads-warning-fill)",
        "high": "var(--ads-bad-fill)",
    }

    width = 320
    parts = []

    # SVG coordinates and colors come only from validated
    # calculation results, not from user-provided HTML.

    for segment in segments:

        left = (
            segment["start"] - start
        ).total_seconds() / total_seconds * width

        right = (
            segment["end"] - start
        ).total_seconds() / total_seconds * width

        left = max(0.0, min(width, left))
        right = max(left, min(width, right))

        color = colors[
            segment["impact"]
        ]

        parts.append(
            f'<rect x="{left:.3f}" y="5" '
            f'width="{right-left:.3f}" height="18" '
            f'style="fill:{color}"/>'
        )

    optimal = data.get("optimal")

    if optimal:

        left = (
            optimal["start"] - start
        ).total_seconds() / total_seconds * width

        right = (
            optimal["end"] - start
        ).total_seconds() / total_seconds * width

        parts.append(
            f'<rect x="{left+1:.3f}" y="2" '
            f'width="{max(0,right-left-2):.3f}" '
            'height="24" rx="3" fill="none" '
            'style="stroke:var(--ads-timeline-optimal)" stroke-width="2"/>'
        )

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="0 0 320 28" '
        'role="img" aria-label="Moonlight timeline">'
        '<rect x="0" y="5" width="320" height="18" '
        'style="fill:var(--ads-timeline-bg)"/>'
        + "".join(parts)
        + '</svg>'
    )

    ui.label(
        labels["timeline"]
    ).classes("ads-optimal-title")

    ui.html(
        svg,
        sanitize=False,
    ).classes("ads-optimal-timeline w-full")

    with ui.element("div").classes(
        "ads-optimal-time-axis"
    ):

        for fraction in (
            0,
            0.25,
            0.5,
            0.75,
            1,
        ):

            moment = (
                start
                + (end - start) * fraction
            )

            ui.label(
                moment.astimezone(zone).strftime(
                    "%H:%M"
                )
            )

    with ui.row().classes(
        "ads-optimal-legend w-full"
    ):

        for impact in (
            "low",
            "moderate",
            "high",
        ):

            with ui.row().classes(
                "ads-optimal-legend-item"
            ):

                ui.element("span").classes(
                    f"ads-optimal-swatch is-{impact}"
                )

                ui.label(
                    labels[impact]
                )


def render_optimal_window(
    result,
    language,
    zone,
    navigate,
):

    data = result.get("moon")

    if not data:
        return

    labels = OPTIMAL_LABELS.get(
        language,
        OPTIMAL_LABELS["en"],
    )

    optimal = data.get("optimal")

    with ui.element("div").classes(
        "ads-optimal-window w-full"
    ):

        render_moon_timeline(
            data,
            labels,
            zone,
        )

        ui.separator()

        if not optimal:

            with ui.row().classes(
                "ads-optimal-status is-unavailable"
            ):

                ui.icon("info")

                ui.label(
                    labels["none"]
                )

            return

        optimized_result = make_optimal_result(
            result
        )

        with ui.row().classes(
            "ads-optimal-status is-available"
        ):

            ui.icon("check_circle")

            ui.label(
                labels["optimal"]
            )

        ui.label(
            optimal_timestamp(
                optimal["start"],
                zone,
            )
        ).classes("ads-optimal-date")

        ui.label(
            optimal_timestamp(
                optimal["end"],
                zone,
            )
        ).classes("ads-optimal-date")

        ui.label(
            optimal_duration(
                optimal["minutes"]
            )
        ).classes("ads-optimal-duration")

        ui.label(
            labels["available"]
        ).classes("ads-optimal-caption")

        if optimal["moon_free"]:

            ui.label(
                labels["moon_free"]
            ).classes("ads-optimal-caption")

        full_window = (
            optimal["start"]
            == result["best"]["start"]
            and optimal["end"]
            == result["best"]["end"]
        )

        if full_window:

            ui.label(
                labels["full"]
            ).classes(
                "ads-optimal-status is-available"
            )

        else:

            # Only show additional action buttons when
            # the optimized window actually differs.

            with ui.element("div").classes(
                "ads-optimal-actions"
            ):

                ui.button(
                    labels["regular"],
                    icon="center_focus_strong",
                    on_click=lambda:
                        navigate(
                            "/plan-target",
                            optimized_result,
                        ),
                ).props(
                    "outline no-caps"
                ).classes(
                    "ads-optimal-action w-full"
                )

                ui.button(
                    labels["mosaic"],
                    icon="grid_view",
                    on_click=lambda:
                        navigate(
                            "/mosaic-planner",
                            optimized_result,
                        ),
                ).props(
                    "outline no-caps"
                ).classes(
                    "ads-optimal-action w-full"
                )

        ui.label(
            labels["estimate"]
        ).classes("ads-optimal-caption")



COMPACT_LABELS = {
    "en": {
        "full": "Full visibility",
        "optimal": "Optimal capture",
        "details": "Astronomical details",
        "window": "Capture window",
        "full_choice": "Full window",
        "optimal_choice": "Optimal window",
        "regular": "Regular capture",
        "mosaic": "Mosaic",
        "altitude": "Maximum object altitude",
        "reference": "Reference image",
        "credits": "Image credits",
        "none": "No low-impact window",
        "unknown": "Not assessed",
        "full_optimal": "Full window is optimal for moonlight",
        "selected": "Selected capture window",
        "estimate": "Moonlight impact is an estimate.",
    },
    "nl": {
        "full": "Volledig zichtbaar",
        "optimal": "Optimale opname",
        "details": "Astronomische details",
        "window": "Opnameperiode",
        "full_choice": "Volledig tijdslot",
        "optimal_choice": "Optimaal tijdslot",
        "regular": "Gewone opname",
        "mosaic": "Mozaïek",
        "altitude": "Maximale objecthoogte",
        "reference": "Referentiebeeld",
        "credits": "Bronvermelding afbeelding",
        "none": "Geen gunstig tijdslot",
        "unknown": "Niet beoordeeld",
        "full_optimal": "Volledig tijdslot gunstig qua maanlicht",
        "selected": "Geselecteerde opnameperiode",
        "estimate": "De invloed van maanlicht is een schatting.",
    },
    "fr": {
        "full": "Visibilité complète",
        "optimal": "Capture optimale",
        "details": "Détails astronomiques",
        "window": "Créneau de capture",
        "full_choice": "Créneau complet",
        "optimal_choice": "Créneau optimal",
        "regular": "Capture normale",
        "mosaic": "Mosaïque",
        "altitude": "Altitude maximale de l'objet",
        "reference": "Image de référence",
        "credits": "Crédits de l'image",
        "none": "Aucun créneau favorable",
        "unknown": "Non évalué",
        "full_optimal": "Tout le créneau est favorable",
        "selected": "Créneau sélectionné",
        "estimate": "Influence lunaire estimée.",
    },
}


def compact_window_text(window, zone):

    first = window["start"].astimezone(zone)
    last = window["end"].astimezone(zone)

    return (
        first.strftime("%d/%m %H:%M")
        + " - "
        + last.strftime("%d/%m %H:%M %Z")
    )


def compact_window_choice(result):

    optimized = make_optimal_result(result)

    if optimized is None:
        return None

    original = result["best"]
    optimal = optimized["best"]

    if (
        original["start"] == optimal["start"]
        and original["end"] == optimal["end"]
    ):
        return None

    return optimized


def render_compact_timeline(data, language, zone):

    segments = data.get("timeline") or []

    if not segments:
        return

    start = data["window_start"]
    end = data["window_end"]

    duration = (end - start).total_seconds()

    if duration <= 0:
        return

    colors = {
        "low": "var(--ads-good-fill)",
        "moderate": "var(--ads-warning-fill)",
        "high": "var(--ads-bad-fill)",
    }

    rectangles = []

    for segment in segments:

        left = (
            segment["start"] - start
        ).total_seconds() / duration * 320

        right = (
            segment["end"] - start
        ).total_seconds() / duration * 320

        left = max(0, min(320, left))
        right = max(left, min(320, right))

        rectangles.append(
            f'<rect x="{left:.3f}" y="0" '
            f'width="{right-left:.3f}" height="10" '
            f'style="fill:{colors[segment["impact"]]}"/>'
        )

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="0 0 320 10" '
        'preserveAspectRatio="none" aria-hidden="true">'
        + "".join(rectangles)
        + '</svg>'
    )

    ui.html(
        svg,
        sanitize=False,
    ).classes("ads-compact-timeline w-full")

    with ui.row().classes(
        "ads-compact-time-axis w-full"
    ):

        for fraction in (0, 0.5, 1):

            moment = start + (end - start) * fraction

            ui.label(
                moment.astimezone(zone).strftime("%H:%M")
            )

    labels = OPTIMAL_LABELS.get(
        language,
        OPTIMAL_LABELS["en"],
    )

    with ui.row().classes(
        "ads-compact-legend w-full"
    ):

        for impact in ("low", "moderate", "high"):

            with ui.row().classes(
                "ads-optimal-legend-item"
            ):

                ui.element("span").classes(
                    f"ads-optimal-swatch is-{impact}"
                )

                ui.label(labels[impact])


def render_compact_object(
    result,
    language,
    zone,
    navigate,
    *,
    latitude,
    longitude,
):

    labels = COMPACT_LABELS.get(
        language,
        COMPACT_LABELS["en"],
    )

    moon_labels = MOON_LABELS.get(
        language,
        MOON_LABELS["en"],
    )

    visibility_labels = LABELS.get(
        language,
        LABELS["en"],
    )

    entry = result["target"]
    status = result["status"]
    best = result.get("best")

    moon = result.get("moon") or {}
    optimal = moon.get("optimal")

    target_id = result["id"]

    legacy_key = next((key for key in TARGETS
                       if normalize_id(key) == normalize_id(target_id)), None)
    image_key = legacy_key or registered_target_image_key(target_id)
    thumbnail = target_thumbnail(image_key) if image_key else None
    credit = target_credit(image_key) if image_key else {}

    optimized_result = (
        compact_window_choice(result)
        if best else None
    )

    with ui.card().classes(
        f"ads-smart-object ads-compact-object is-{status}"
    ):

        # ----------------------------------------------------
        # Compact object identity
        # ----------------------------------------------------

        with ui.element("div").classes(
            "ads-smart-object-header"
        ):

            with ui.element("div").classes(
                "ads-smart-thumbnail-frame"
            ):

                if thumbnail:

                    ui.image(
                        thumbnail
                    ).props(
                        "fit=contain ratio=1.333333"
                    ).classes(
                        "ads-smart-thumbnail"
                    ).tooltip(
                        labels["reference"]
                    )

                else:

                    with ui.element("div").classes(
                        "ads-smart-thumbnail-placeholder"
                    ):

                        ui.icon("auto_awesome")

            with ui.column().classes(
                "ads-smart-object-identity"
            ):

                ui.label(
                    entry.get(language, entry["en"])
                ).classes("ads-smart-object-name")

                ui.label(
                    target_id
                ).classes("ads-smart-help")
                metadata_labels = ADVANCED_LABELS.get(language, ADVANCED_LABELS['en'])
                metadata_parts = []
                if entry.get('magnitude') is not None:
                    metadata_parts.append(f"{metadata_labels['magnitude_short']}: {entry['magnitude']}")
                if entry.get('size'):
                    metadata_parts.append(f"{metadata_labels['size_short']}: {entry['size']}")
                if entry.get('constellation'):
                    metadata_parts.append(f"{metadata_labels['constellation_short']}: {entry['constellation']}")
                if metadata_parts:
                    ui.label(' · '.join(metadata_parts)).classes('ads-smart-help')

                ui.label(
                    visibility_labels[status]
                ).classes("ads-smart-object-status")

                if result.get("spot"):

                    with ui.row().classes("ads-compact-spot"):

                        ui.icon("place")

                        ui.label(
                            f'{t("catalog_spot")}: {result["spot"]}'
                        )

                if moon:

                    impact = moon["impact"]

                    with ui.row().classes(
                        f"ads-compact-impact is-{impact}"
                    ):

                        ui.icon("dark_mode")

                        ui.label(
                            moon_labels[impact]
                        )

        # ----------------------------------------------------
        # Essential observation information
        # ----------------------------------------------------

        if best:

            ui.separator()

            with ui.element("div").classes(
                "ads-compact-window-grid"
            ):

                with ui.column().classes(
                    "ads-compact-window-cell"
                ):

                    ui.label(
                        labels["full"]
                    ).classes("ads-compact-caption")

                    ui.label(
                        optimal_duration(best["minutes"])
                    ).classes(
                        "ads-compact-duration"
                    )

                    ui.label(
                        compact_window_text(best, zone)
                    ).classes(
                        "ads-compact-window-time"
                    )

                with ui.column().classes(
                    "ads-compact-window-cell"
                ):

                    ui.label(
                        labels["optimal"]
                    ).classes("ads-compact-caption")

                    if optimal:

                        ui.label(
                            optimal_duration(
                                optimal["minutes"]
                            )
                        ).classes(
                            "ads-compact-duration is-optimal"
                        )

                        ui.label(
                            compact_window_text(
                                optimal, zone
                            )
                        ).classes(
                            "ads-compact-window-time"
                        )

                    else:

                        ui.label(
                            labels["none"]
                            if moon else labels["unknown"]
                        ).classes(
                            "ads-compact-no-optimal"
                        )

            if moon:

                render_compact_timeline(
                    moon,
                    language,
                    zone,
                )

        # ----------------------------------------------------
        # Expandable astronomical details
        # ----------------------------------------------------

        with ui.expansion(
            labels["details"],
            icon="info_outline",
            value=False,
        ).classes(
            "ads-compact-details w-full"
        ):

            with ui.column().classes(
                "ads-compact-details-content w-full"
            ):

                ui.label(
                    f'RA: {entry["ra"]:.4f} h'
                ).classes("ads-smart-help")

                ui.label(
                    f'Dec: {entry["dec"]:.4f} deg'
                ).classes("ads-smart-help")

                if best:

                    ui.label(
                        labels["altitude"]
                        + f': {best["peak_altitude"]:.0f} deg'
                    ).classes("ads-smart-help")

                    ui.linear_progress(
                        value=max(
                            0,
                            min(
                                1,
                                best["peak_altitude"] / 90,
                            ),
                        ),
                        show_value=False,
                    ).props(
                        "color=positive"
                        if status == "good"
                        else "color=warning"
                    )

                    ui.label(
                        optimal_timestamp(
                            best["start"], zone
                        )
                        + " - "
                        + optimal_timestamp(
                            best["end"], zone
                        )
                    ).classes("ads-smart-help")

                    chart_host = ui.column().classes("w-full")

                    def show_chart():
                        chart_button.disable()
                        try:
                            with chart_host:
                                render_altitude_chart(
                                    ra=entry["ra"],
                                    dec=entry["dec"],
                                    latitude=latitude,
                                    longitude=longitude,
                                    window=best,
                                    optimal=optimal,
                                    timezone_name=zone.key,
                                    language=language,
                                    min_altitude=result.get("min_altitude", 25.0),
                                    spot=result.get("spot"),
                                    horizon=result.get("horizon"),
                                )
                            chart_button.set_visibility(False)
                        except Exception:
                            chart_host.clear()
                            chart_button.enable()
                            ui.notify(visibility_labels["error"], type="warning")

                    chart_button = ui.button(
                        COLLECTION_LABELS.get(language, COLLECTION_LABELS["en"])["chart"],
                        icon="show_chart", on_click=show_chart,
                    ).props("outline no-caps")

                    render_moon_assessment(
                        result,
                        language,
                    )

                    if optimal:

                        ui.label(
                            OPTIMAL_LABELS.get(
                                language,
                                OPTIMAL_LABELS["en"],
                            )["estimate"]
                        ).classes("ads-smart-help")

                        if optimal["moon_free"]:

                            ui.label(
                                OPTIMAL_LABELS.get(
                                    language,
                                    OPTIMAL_LABELS["en"],
                                )["moon_free"]
                            ).classes("ads-smart-help")

                if credit:

                    ui.separator()

                    ui.label(
                        labels["credits"]
                    ).classes("ads-compact-caption")

                    with ui.row().classes(
                        "ads-smart-image-credit w-full"
                    ):

                        if credit.get("source"):

                            ui.link(
                                credit.get(
                                    "file",
                                    labels["reference"],
                                ),
                                credit["source"],
                                new_tab=True,
                            )

                        if credit.get("author"):
                            ui.label(credit["author"])

                        if credit.get("license_url"):

                            ui.link(
                                credit.get("license", "License"),
                                credit["license_url"],
                                new_tab=True,
                            )

                        elif credit.get("license"):
                            ui.label(credit["license"])

                        if credit.get("modifications"):
                            ui.label(
                                credit["modifications"]
                            )

        if not best:
            return

        # ----------------------------------------------------
        # One window selector and only two planning buttons
        # ----------------------------------------------------

        with ui.column().classes(
            "ads-compact-action-area w-full"
        ):

            choices = {
                "full": result,
            }

            if optimized_result is not None:

                choices["optimal"] = optimized_result

                radio_options = {
                    "optimal": (
                        labels["optimal_choice"]
                        + " - "
                        + optimal_duration(
                            optimized_result["best"]["minutes"]
                        )
                    ),
                    "full": (
                        labels["full_choice"]
                        + " - "
                        + optimal_duration(
                            best["minutes"]
                        )
                    ),
                }

                ui.label(
                    labels["window"]
                ).classes("ads-compact-caption")

                window_select = ui.radio(
                    radio_options,
                    value="optimal",
                ).props("dense").classes(
                    "ads-compact-window-choice"
                )

            else:

                window_select = None

                if optimal:

                    ui.label(
                        labels["full_optimal"]
                    ).classes(
                        "ads-compact-full-optimal"
                    )

            selected_label = ui.label("").classes(
                "ads-compact-selected-time"
            )

            def selected_result():

                if window_select is None:
                    return result

                return choices.get(
                    window_select.value,
                    result,
                )

            def refresh_selected_window():

                selected = selected_result()

                selected_label.set_text(
                    labels["selected"]
                    + ": "
                    + compact_window_text(
                        selected["best"],
                        zone,
                    )
                )

            if window_select is not None:

                window_select.on_value_change(
                    lambda _: refresh_selected_window()
                )

            refresh_selected_window()

            with ui.element("div").classes(
                "ads-compact-action-grid"
            ):

                ui.button(
                    labels["regular"],
                    icon="center_focus_strong",
                    on_click=lambda:
                        navigate(
                            "/plan-target",
                            selected_result(),
                        ),
                ).props(
                    "outline no-caps"
                ).classes(
                    "ads-smart-action w-full"
                )

                ui.button(
                    labels["mosaic"],
                    icon="grid_view",
                    on_click=lambda:
                        navigate(
                            "/mosaic-planner",
                            selected_result(),
                        ),
                ).props(
                    "outline no-caps"
                ).classes(
                    "ads-smart-action w-full"
                )


COLLECTION_LABELS = {'en': {'collection': 'Object collection',
        'recommended': 'Recommended (12)',
        'full': 'Full DSO catalogue',
        'search': 'Search name or identifier',
        'category': 'Object category',
        'all': 'All types',
        'galaxies': 'Galaxies',
        'nebulae': 'Nebulae',
        'clusters': 'Star clusters',
        'stars': 'Stars',
        'other': 'Other',
        'visible': 'Only objects with a suitable window',
        'previous': 'Previous',
        'next': 'Next',
        'page': 'Page',
        'shown': 'Showing',
        'matched': 'Matching objects',
        'rank': 'Sorted by visibility and duration, not Moonlight. Moonlight is assessed per page.',
        'chart': 'Show altitude chart',
        'empty': 'No matching objects.',
        'expired': 'This window has started. Find suitable objects again.'},
 'nl': {'collection': 'Objectcollectie',
        'recommended': 'Aanbevolen (12)',
        'full': 'Volledige DSO-catalogus',
        'search': 'Zoek naam of identificatie',
        'category': 'Objectcategorie',
        'all': 'Alle types',
        'galaxies': 'Sterrenstelsels',
        'nebulae': 'Nevels',
        'clusters': 'Sterrenhopen',
        'stars': 'Sterren',
        'other': 'Overige',
        'visible': 'Alleen objecten met geschikt tijdslot',
        'previous': 'Vorige',
        'next': 'Volgende',
        'page': 'Pagina',
        'shown': 'Getoond',
        'matched': 'Overeenkomende objecten',
        'rank': 'Gesorteerd op zichtbaarheid en duur, niet op maanlicht. Maanlicht wordt per pagina '
                'beoordeeld.',
        'chart': 'Toon hoogtegrafiek',
        'empty': 'Geen overeenkomende objecten.',
        'expired': 'Dit tijdslot is begonnen. Zoek opnieuw geschikte objecten.'},
 'fr': {'collection': 'Collection d’objets',
        'recommended': 'Recommandés (12)',
        'full': 'Catalogue DSO complet',
        'search': 'Rechercher un nom ou identifiant',
        'category': 'Catégorie d’objet',
        'all': 'Tous les types',
        'galaxies': 'Galaxies',
        'nebulae': 'Nébuleuses',
        'clusters': 'Amas stellaires',
        'stars': 'Étoiles',
        'other': 'Autres',
        'visible': 'Uniquement les objets avec un créneau adapté',
        'previous': 'Précédent',
        'next': 'Suivant',
        'page': 'Page',
        'shown': 'Affichage',
        'matched': 'Objets correspondants',
        'rank': 'Tri par visibilité et durée, pas par lumière lunaire. La lumière lunaire est évaluée par '
                'page.',
        'chart': 'Afficher le graphique d’altitude',
        'empty': 'Aucun objet correspondant.',
        'expired': 'Ce créneau a commencé. Relancez la recherche.'}}

ADVANCED_LABELS = {'en': {'advanced': 'Advanced filters', 'altitude': 'Minimum altitude (°)', 'duration': 'Minimum available duration (min)', 'magnitude': 'Maximum magnitude (lower is brighter)', 'size': 'Minimum major axis (arcmin)', 'constellation': 'Constellation (catalogue name or code)', 'moon_rank': 'Rank by low moonlight window', 'moon_order': 'Selected visibility window of each matching object assessed; longest low-impact period first.', 'missing': 'Unknown metadata is excluded only when its filter is active. Size is a catalogue estimate.', 'meta': 'Catalogue data', 'magnitude_short': 'Magnitude', 'size_short': 'Angular size', 'constellation_short': 'Constellation'}, 'nl': {'advanced': 'Geavanceerde filters', 'altitude': 'Minimale hoogte (°)', 'duration': 'Minimale beschikbare duur (min)', 'magnitude': 'Maximale magnitude (lager is helderder)', 'size': 'Minimale grootste as (boogminuten)', 'constellation': 'Sterrenbeeld (catalogusnaam of code)', 'moon_rank': 'Sorteren op gunstige maanlichtperiode', 'moon_order': 'Het gekozen zichtbaarheidstijdslot van elk passend object is beoordeeld; langste periode met lage invloed eerst.', 'missing': 'Onbekende gegevens worden alleen bij een actief filter uitgesloten. Grootte is een catalogusschatting.', 'meta': 'Catalogusgegevens', 'magnitude_short': 'Magnitude', 'size_short': 'Hoekgrootte', 'constellation_short': 'Sterrenbeeld'}, 'fr': {'advanced': 'Filtres avancés', 'altitude': 'Altitude minimale (°)', 'duration': 'Durée minimale disponible (min)', 'magnitude': 'Magnitude maximale (plus faible = plus brillant)', 'size': 'Grand axe minimal (minutes d’arc)', 'constellation': 'Constellation (nom ou code du catalogue)', 'moon_rank': 'Trier par créneau lunaire favorable', 'moon_order': 'Créneau de visibilité retenu pour chaque objet évalué ; période de faible influence la plus longue en premier.', 'missing': 'Les données inconnues sont exclues uniquement si le filtre correspondant est actif. Taille estimée.', 'meta': 'Données du catalogue', 'magnitude_short': 'Magnitude', 'size_short': 'Taille angulaire', 'constellation_short': 'Constellation'}}


def catalogue_size_arcmin(value):
    """Return the estimated major axis in arcminutes, or None.

    Shared catalogue sizes include 63'x178', 6.7', 178x63',
    and numeric arcminutes. Each axis may also have an explicit unit.
    A single unit applies to both axes when the other is omitted.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) and 0 < number <= 21600 else None
    text = str(value).strip().lower()
    text = text.translate(str.maketrans({"′": "'", "’": "'", '″': '"', '”': '"'}))
    number = r"(\d+(?:[.,]\d+)?)"
    unit = r"(arcminutes?|arcmins?|arcseconds?|arcsecs?|degrees?|deg|[°'\"])?"
    axis = number + r"\s*" + unit
    match = re.fullmatch(axis + r"(?:\s*[x×]\s*" + axis + r")?", text)
    if not match:
        return None
    a, ua, b, ub = match.groups()

    def to_arcmin(raw, suffix):
        n = float(raw.replace(',', '.'))
        suffix = suffix or ''
        if suffix in ('°', 'deg', 'degree', 'degrees'):
            n *= 60
        elif suffix == '"' or suffix.startswith('arcsec'):
            n /= 60
        return n

    axes = [to_arcmin(a, ua or ub)]
    if b is not None:
        axes.append(to_arcmin(b, ub or ua))
    if not all(math.isfinite(n) and 0 < n <= 21600 for n in axes):
        return None
    return max(axes)


def filter_observation_metadata(catalogue, magnitude=None, size=None, constellation=''):
    if magnitude is not None and (not math.isfinite(magnitude) or not -30 <= magnitude <= 40):
        raise ValueError('Invalid magnitude')
    if size is not None and (not math.isfinite(size) or not 0 <= size <= 21600):
        raise ValueError('Invalid angular size')
    constellation = str(constellation or '').strip().casefold()
    result = {}
    for key, entry in catalogue.items():
        mag = entry.get('magnitude')
        major = catalogue_size_arcmin(entry.get('size'))
        if magnitude is not None and (not isinstance(mag, (int, float)) or not math.isfinite(mag) or mag > magnitude):
            continue
        if size is not None and (major is None or major < size):
            continue
        if constellation and constellation not in str(entry.get('constellation') or '').casefold():
            continue
        result[key] = entry
    return result


def evaluate_filtered_catalogue(catalogue, latitude, longitude, day, zone, min_altitude, min_duration,
                                spots=None):
    rows = evaluate_catalogue(catalogue, latitude, longitude, day, zone,
                              min_altitude=min_altitude, min_window_minutes=min_duration, spots=spots)
    for row in rows:
        row["min_altitude"] = min_altitude
    return rows


def rank_moon_rows(rows):
    def key(row):
        best = row.get('best') or {}
        moon = row.get('moon') or {}
        optimal = moon.get('optimal') or {}
        # Unknown assessments are never ranked as favourable.
        tier = {'low': 0, 'moderate': 1, 'high': 2}.get(moon.get('impact'), 3)
        return (not bool(best), -optimal.get('minutes', 0), tier, -best.get('minutes', 0))
    return sorted(rows, key=key)

OBSERVATION_PAGE_SIZE = 12


def observation_collection(collection, category="all", query="", *, shared=None, metadata=False):
    """Keep legacy coordinates for quick selections; shared coordinates for full mode."""
    if collection == "recommended" and category == "all" and not query.strip() and not metadata:
        return {key: dict(entry) for key, entry in TARGETS.items()}
    if shared is None:
        shared = load_ads_catalogue(curated=TARGETS)
    if collection == "recommended":
        pool = {}
        for key, legacy in TARGETS.items():
            identifier = normalize_id(key)
            if identifier in shared:
                pool[identifier] = {**shared[identifier], **legacy}
    elif collection == "full":
        pool = shared
    else:
        raise ValueError("Invalid object collection")
    # Use the existing adapter's search and pagination, not a second search engine.
    result = {}
    offset = 0
    while True:
        page = search_catalogue(pool, query, category=category, limit=200, offset=offset)
        for entry in page["items"]:
            key = entry["id"]
            if collection == "recommended":
                key = next(k for k in TARGETS if normalize_id(k) == key)
            result[key] = entry
        offset += len(page["items"])
        if offset >= page["total"] or not page["items"]:
            break
    return result


def observation_page(rows, page, visible_only):
    selected = [row for row in rows if row.get("best")] if visible_only else rows
    pages = max(1, (len(selected) + OBSERVATION_PAGE_SIZE - 1) // OBSERVATION_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * OBSERVATION_PAGE_SIZE
    return selected[start:start + OBSERVATION_PAGE_SIZE], page, pages, len(selected)


def build_observation_planner(
    *,
    dwarf_uid: str = "",
    initial_site: str = "",
) -> None:

    language = get_language()
    labels = LABELS.get(language, LABELS["en"])
    collection_labels = COLLECTION_LABELS.get(language, COLLECTION_LABELS["en"])
    advanced = ADVANCED_LABELS.get(language, ADVANCED_LABELS["en"])

    def label(key):
        return labels[key]

    sites = [
        site for site in list_site_entries()
        if site.latitude is not None
        and site.longitude is not None
    ]

    site_map = {
        site.name: site
        for site in sites
    }

    with ui.card().classes("ads-smart-planner w-full"):

        ui.label(label("title")).classes(
            "ads-smart-title"
        )

        ui.label(label("help")).classes(
            "ads-smart-help"
        )

        if not sites:

            ui.label(label("missing")).classes(
                "ads-smart-help"
            )

            ui.button(
                label("sites"),
                icon="location_on",
                on_click=lambda: ui.navigate.to("/sites"),
            ).props("outline no-caps")

            return

        default_site = (
            initial_site if initial_site in site_map
            else sites[0].name
        )

        def tonight(site_name):

            site = site_map[site_name]

            local_now = datetime.now(
                ZoneInfo(site.timezone)
            )

            return local_now.date().isoformat()

        with ui.element("div").classes(
            "ads-smart-input-grid"
        ):

            site_select = ui.select(
                options=list(site_map),
                value=default_site,
                label=label("site"),
            ).props("outlined dense").classes("w-full")

            # Where the Dwarf is set down (Sites page): its horizon hides
            # what is behind the trees and roofs. Not shown without spots.
            spot_select = ui.select(
                options={"all": t("catalog_spot_all")},
                value="all",
                label=t("catalog_spot"),
            ).props("outlined dense").classes("w-full")

            night = ui.input(
                label=label("date"),
            ).props("outlined dense type=date").classes("w-full")

            try:
                night.value = tonight(default_site)
            except Exception:
                night.value = date.today().isoformat()

        with ui.element("div").classes("ads-smart-input-grid"):
            collection = ui.select(
                {key: collection_labels[key] for key in ("recommended", "full")},
                value="recommended", label=collection_labels["collection"],
            ).props("outlined dense").classes("w-full")
            category = ui.select(
                {key: collection_labels[key] for key in
                 ("all", "galaxies", "nebulae", "clusters", "stars", "other")},
                value="all", label=collection_labels["category"],
            ).props("outlined dense").classes("w-full")
            search_input = ui.input(label=collection_labels["search"]).props(
                "outlined dense clearable"
            ).classes("w-full")
            visible_only = ui.checkbox(collection_labels["visible"], value=True)

        with ui.expansion(advanced['advanced'], icon='tune', value=False).classes('w-full'):
            with ui.element('div').classes('ads-smart-input-grid'):
                min_altitude = ui.number(advanced['altitude'], value=25, min=0, max=90, step=1).props('outlined dense').classes('w-full')
                min_duration = ui.number(advanced['duration'], value=15, min=15, max=720, step=5).props('outlined dense').classes('w-full')
                max_magnitude = ui.number(advanced['magnitude'], min=-30, max=40, step=0.1).props('outlined dense clearable').classes('w-full')
                min_size = ui.number(advanced['size'], min=0, max=21600, step=1).props('outlined dense clearable').classes('w-full')
                constellation = ui.input(advanced['constellation']).props('outlined dense clearable').classes('w-full')
                moon_rank = ui.checkbox(advanced['moon_rank'], value=False)
            ui.label(advanced['missing']).classes('ads-smart-help')

        with ui.row().classes("w-full items-center gap-2"):

            def set_tonight():
                try:
                    night.value = tonight(site_select.value)
                except Exception as exc:
                    ui.notify(str(exc), type="warning")

            tonight_button = ui.button(
                label("today"),
                icon="today",
                on_click=set_tonight,
            ).props("outline no-caps")

            find_button = ui.button(
                label("find"),
                icon="search",
            ).props("unelevated no-caps").classes(
                "ads-smart-find"
            )

        ui.label(label("details")).classes("ads-smart-help")
        warning = ui.label(label("warning")).classes("ads-smart-help")

        def chosen_spot():
            """None: every spot of the site, "": without horizon."""
            choice = spot_select.value or "all"
            return {"all": None, "none": ""}.get(choice, choice[5:])

        def show_warning():
            used = spot_select.visible and chosen_spot() != ""
            warning.set_text(label("warning_spot" if used else "warning"))

        def fill_spots():
            names = [name for name, _ in spots_of_site(site_select.value)]
            spot_select.set_options({
                "all": t("catalog_spot_all"),
                "none": t("catalog_spot_none"),
                **{f"spot:{name}": name for name in names},
            }, value="all")
            spot_select.set_visibility(bool(names))
            show_warning()

        fill_spots()
        site_select.on_value_change(fill_spots)
        spot_select.on_value_change(show_warning)

        ui.label({
            "en": "Reference images are illustrative. Your own capture may differ.",
            "nl": "De referentiebeelden zijn voorbeelden. Je eigen opname kan verschillen.",
            "fr": "Les images sont indicatives. Vos captures peuvent différer.",
        }.get(
            language,
            "Reference images are illustrative. Your own capture may differ.",
        )).classes("ads-smart-help")

        results = ui.column().classes(
            "ads-smart-results w-full gap-3"
        )

        def navigate_to(route, result, site, day):

            entry = result["target"]
            best = result["best"]
            if best["start"] <= datetime.now(best["start"].tzinfo):
                ui.notify(collection_labels["expired"], type="warning")
                return

            params = {
                "id": result["id"],
                "name": entry.get(language, entry["en"]),
                "ra": entry["ra"],
                "dec": entry["dec"],
                "site": site.name,
                "lat": site.latitude,
                "lon": site.longitude,
                "date": day.isoformat(),
                "start": best["start"].isoformat(),
                "end": best["end"].isoformat(),
            }

            if result.get("spot"):
                params["spot"] = result["spot"]
            elif spot_select.visible:
                params["spot"] = ""

            if dwarf_uid:
                params["dwarf_uid"] = dwarf_uid

            ui.navigate.to(
                route + "?" + urlencode(params)
            )

        state = {"rows": [], "site": None, "day": None, "page": 0,
                 "generation": 0, "busy": False, "moon_cache": {}}
        controls = (find_button, tonight_button, site_select, spot_select, night, collection, category,
                    search_input, visible_only, min_altitude, min_duration,
                    max_magnitude, min_size, constellation, moon_rank)

        def set_busy(value):
            state["busy"] = value
            for control in controls:
                control.disable() if value else control.enable()

        def clear_results():
            state["generation"] += 1
            state.update(rows=[], site=None, day=None, page=0, moon_cache={})
            results.clear()

        for control in controls[2:]:
            control.on_value_change(lambda _: clear_results())

        async def render_page(page):
            site, day = state["site"], state["day"]
            if site is None:
                return
            generation = state["generation"]
            rows = state["rows"]
            subset, page, pages, total = observation_page(rows, page, bool(visible_only.value))
            cache = state["moon_cache"]
            missing = [row for row in subset if row["id"] not in cache]
            results.clear()
            if missing:
                assessed = await run.cpu_bound(
                    assess_observation_rows, missing,
                    float(site.latitude), float(site.longitude),
                )
                if generation != state["generation"]:
                    return
                cache.update({row["id"]: row for row in assessed})
            if generation != state["generation"]:
                return
            state["page"] = page
            zone = ZoneInfo(site.timezone)
            suitable = sum(row["best"] is not None for row in rows)
            with results:
                ui.label(f'{label("summary")}: {suitable}/{len(rows)}').classes("ads-smart-title")
                ui.label(f'{collection_labels["matched"]}: {len(rows)}').classes("ads-smart-help")
                if not rows:
                    ui.label(collection_labels["empty"]).classes("ads-smart-help")
                elif not suitable:
                    ui.label(label("none")).classes("ads-smart-help")
                if total:
                    first = page * OBSERVATION_PAGE_SIZE + 1
                    last = first + len(subset) - 1
                    ui.label(f'{collection_labels["shown"]}: {first}–{last}/{total}').classes("ads-smart-help")
                    ui.label(advanced["moon_order"] if moon_rank.value else collection_labels["rank"]).classes("ads-smart-help")
                if pages > 1:
                    async def previous_page():
                        await change_page(page - 1)

                    async def next_page():
                        await change_page(page + 1)

                    with ui.row().classes("w-full items-center justify-between"):
                        prev = ui.button(collection_labels["previous"], icon="chevron_left",
                                         on_click=previous_page).props("outline no-caps")
                        ui.label(f'{collection_labels["page"]} {page+1}/{pages}')
                        nxt = ui.button(collection_labels["next"], icon="chevron_right",
                                        on_click=next_page).props("outline no-caps")
                        if page == 0:
                            prev.disable()
                        if page == pages - 1:
                            nxt.disable()
                with ui.element("div").classes("ads-smart-results-grid"):
                    for row in subset:
                        render_compact_object(
                            cache[row["id"]], language, zone,
                            lambda route, selected: navigate_to(route, selected, site, day),
                            latitude=float(site.latitude), longitude=float(site.longitude),
                        )

        async def change_page(page):
            if state["busy"] or state["site"] is None:
                return
            set_busy(True)
            try:
                await render_page(page)
            except Exception as exc:
                clear_results()
                ui.notify(f'{label("error")}: {exc}', type="negative")
            finally:
                set_busy(False)

        async def calculate():
            if state["busy"]:
                return
            site = site_map.get(site_select.value)
            if site is None:
                ui.notify(label("select_site"), type="warning")
                return
            try:
                day = date.fromisoformat(str(night.value))
            except ValueError:
                ui.notify(label("error"), type="warning")
                return
            set_busy(True)
            clear_results()
            generation = state["generation"]
            try:
                magnitude = max_magnitude.value
                size = min_size.value
                constellation_text = str(constellation.value or '').strip()
                altitude_value = float(min_altitude.value)
                duration_value = float(min_duration.value)
                if not duration_value.is_integer():
                    raise ValueError('Minimum duration must be a whole number')
                catalogue = observation_collection(
                    collection.value, category.value, str(search_input.value or ""),
                    metadata=(magnitude is not None or size is not None or bool(constellation_text)),
                )
                catalogue = filter_observation_metadata(catalogue, magnitude, size, constellation_text)
                rows = await run.cpu_bound(
                    evaluate_filtered_catalogue, catalogue, float(site.latitude),
                    float(site.longitude), day, site.timezone, altitude_value, int(duration_value),
                    chosen_spots(site.name, chosen_spot()),
                )
                if moon_rank.value:
                    assessed = await run.cpu_bound(assess_observation_rows, rows, float(site.latitude), float(site.longitude))
                    if generation != state['generation']:
                        return
                    rows = rank_moon_rows(assessed)
                    state['moon_cache'] = {row['id']: row for row in rows}
                if generation != state["generation"]:
                    return
                state.update(rows=rows, site=site, day=day)
                await render_page(0)
            except Exception as exc:
                clear_results()
                ui.notify(f'{label("error")}: {exc}', type="negative")
            finally:
                set_busy(False)

        find_button.on_click(calculate)
