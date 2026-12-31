
"""Shared offline target selection for observation planners."""

from __future__ import annotations

import math
import logging
from urllib.parse import urlencode
from datetime import datetime, date
from collections.abc import Mapping

from nicegui import ui

from components.i18n import get_language
from components.astronomy_catalogue import adapt_entry, normalize_id
from components.astronomy_chart import (
    render_altitude_chart,
    chart_text,
)
from components.target_visibility import (
    resolve_observation_context,
    spots_of_site,
    context_signature,
    calculate_target_visibility,
    choose_capture_window,
    window_parameters,
    format_window,
)

from components.target_thumbnails import (
    target_thumbnail,
    target_credit,
    registered_target_image_key,
)


# Approximate J2000 coordinates.
# Right ascension in decimal hours.
# Declination in decimal degrees.

TARGETS = {
    "M31": {
        "en": "Andromeda Galaxy",
        "nl": "Andromedastelsel",
        "fr": "Galaxie d'Andromède",
        "ra": 0.7123,
        "dec": 41.2692,
    },
    "M42": {
        "en": "Orion Nebula",
        "nl": "Orionnevel",
        "fr": "Nébuleuse d'Orion",
        "ra": 5.5881,
        "dec": -5.3911,
    },
    "M45": {
        "en": "Pleiades",
        "nl": "Plejaden",
        "fr": "Pléiades",
        "ra": 3.79,
        "dec": 24.1167,
    },
    "M33": {
        "en": "Triangulum Galaxy",
        "nl": "Driehoekstelsel",
        "fr": "Galaxie du Triangle",
        "ra": 1.5641,
        "dec": 30.6602,
    },
    "M51": {
        "en": "Whirlpool Galaxy",
        "nl": "Draaikolkstelsel",
        "fr": "Galaxie du Tourbillon",
        "ra": 13.4979,
        "dec": 47.1952,
    },
    "M81": {
        "en": "Bode's Galaxy",
        "nl": "Bodestelsel",
        "fr": "Galaxie de Bode",
        "ra": 9.9259,
        "dec": 69.0653,
    },
    "M82": {
        "en": "Cigar Galaxy",
        "nl": "Sigaarstelsel",
        "fr": "Galaxie du Cigare",
        "ra": 9.9313,
        "dec": 69.6797,
    },
    "M27": {
        "en": "Dumbbell Nebula",
        "nl": "Halternevel",
        "fr": "Nébuleuse de l'Haltère",
        "ra": 19.9934,
        "dec": 22.7212,
    },
    "M57": {
        "en": "Ring Nebula",
        "nl": "Ringnevel",
        "fr": "Nébuleuse de l'Anneau",
        "ra": 18.8931,
        "dec": 33.0285,
    },
    "M13": {
        "en": "Great Hercules Cluster",
        "nl": "Grote Herculescluster",
        "fr": "Amas d'Hercule",
        "ra": 16.6949,
        "dec": 36.4613,
    },
    "NGC 7000": {
        "en": "North America Nebula",
        "nl": "Noord-Amerikanevel",
        "fr": "Nébuleuse Amérique du Nord",
        "ra": 20.9833,
        "dec": 44.3333,
    },
    "NGC 2237": {
        "en": "Rosette Nebula",
        "nl": "Rozettenevel",
        "fr": "Nébuleuse de la Rosette",
        "ra": 6.5333,
        "dec": 4.95,
    },
}


LABELS = {
    "en": {
        "title": "What would you like to photograph?",
        "help": "Choose a known object or enter your own coordinates.",
        "choose": "Choose an object",
        "manual": "Enter custom coordinates",
        "name": "Object name",
        "ra": "Right ascension (hours)",
        "dec": "Declination (degrees)",
        "regular": "Plan a regular capture",
        "mosaic": "Plan a mosaic",
        "regular_hint": "Photograph one astronomical object.",
        "mosaic_hint": "Photograph a larger area using several images.",
        "invalid": "Please select a target or enter valid coordinates.",
        "range": "RA: 0 to less than 24 hours. Dec: -90 to +90 degrees.",
        "notice": "Visibility depends on your location and observation time.",
        "advanced": "Advanced coordinates",
        "ready": "Target selected",
        "empty": "Select an object above to start planning.",
    },
    "nl": {
        "title": "Wat wil je fotograferen?",
        "help": "Kies een bekend hemelobject of voer zelf coördinaten in.",
        "choose": "Kies een hemelobject",
        "manual": "Zelf coördinaten invoeren",
        "name": "Naam van het object",
        "ra": "Rechte klimming (uren)",
        "dec": "Declinatie (graden)",
        "regular": "Gewone opname plannen",
        "mosaic": "Mozaïek plannen",
        "regular_hint": "Fotografeer een astronomisch object.",
        "mosaic_hint": "Fotografeer een groter gebied in meerdere delen.",
        "invalid": "Selecteer een object of voer geldige coördinaten in.",
        "range": "RA: 0 tot minder dan 24 uur. Dec: -90 tot +90 graden.",
        "notice": "Zichtbaarheid hangt af van je locatie en het tijdstip.",
        "advanced": "Geavanceerde coördinaten",
        "ready": "Object geselecteerd",
        "empty": "Selecteer hierboven een object om te beginnen.",
    },
    "fr": {
        "title": "Que souhaitez-vous photographier ?",
        "help": "Choisissez un objet ou entrez vos coordonnées.",
        "choose": "Choisir un objet",
        "manual": "Entrer les coordonnées",
        "name": "Nom de l'objet",
        "ra": "Ascension droite (heures)",
        "dec": "Déclinaison (degrés)",
        "regular": "Planifier une capture",
        "mosaic": "Planifier une mosaïque",
        "regular_hint": "Photographier un objet astronomique.",
        "mosaic_hint": "Photographier une grande zone en plusieurs images.",
        "invalid": "Choisissez un objet ou des coordonnées valides.",
        "range": "RA : 0 à moins de 24 h. Dec : -90 à +90 degrés.",
        "notice": "La visibilité dépend du lieu et de l'heure.",
        "advanced": "Coordonnées avancées",
        "ready": "Objet sélectionné",
        "empty": "Choisissez un objet ci-dessus pour commencer.",
    },
}


def target_text(key: str) -> str:
    language = get_language()
    return LABELS.get(language, LABELS["en"])[key]



SYNC_LABELS = {
    "en": {
        "active": "Active target on page load",
        "draft": "New selection - not yet applied",
        "same": "Target synchronized",
        "changed": "New target selected",
        "custom": "Custom target",
        "preserve": "The imported observation window will be preserved if the planning context is unchanged.",
        "discard": "The previous observation window will not be reused for this target.",
        "reference": "Reference image",
        "missing": "No preview available",
        "none": "No active target loaded",
        "reset": "Restore loaded target",
        "manual": "Custom coordinates",
        "multiple": "A multi-target plan is loaded. Choosing one object creates a new single-target plan.",
        "time_warning": "Visibility must be checked again before scheduling.",
        "preview": "Selection preview",
        "device_error": "Could not read the current planner settings. Try again.",
    },

    "nl": {
        "active": "Actief object bij laden",
        "draft": "Nieuwe selectie - nog niet toegepast",
        "same": "Object gesynchroniseerd",
        "changed": "Nieuw object geselecteerd",
        "custom": "Handmatig object",
        "preserve": "Het overgenomen tijdslot blijft behouden als de planningscontext niet gewijzigd is.",
        "discard": "Het vorige tijdslot wordt niet overgenomen voor dit object.",
        "reference": "Referentiebeeld",
        "missing": "Geen voorbeeld beschikbaar",
        "none": "Geen actief object geladen",
        "reset": "Geladen object herstellen",
        "manual": "Handmatige coördinaten",
        "multiple": "Er is een planning met meerdere objecten geladen. Een nieuwe selectie maakt een planning voor een object.",
        "time_warning": "Controleer de zichtbaarheid opnieuw voordat je de opname plant.",
        "preview": "Voorbeeld van selectie",
        "device_error": "De huidige plannerinstellingen konden niet worden gelezen. Probeer opnieuw.",
    },

    "fr": {
        "active": "Objet actif au chargement",
        "draft": "Nouvelle sélection - pas encore appliquée",
        "same": "Objet synchronisé",
        "changed": "Nouvel objet sélectionné",
        "custom": "Objet personnalisé",
        "preserve": "Le créneau importé sera conservé si le contexte reste inchangé.",
        "discard": "Le créneau précédent ne sera pas réutilisé pour cet objet.",
        "reference": "Image de référence",
        "missing": "Aperçu indisponible",
        "none": "Aucun objet actif",
        "reset": "Restaurer l'objet chargé",
        "manual": "Coordonnées manuelles",
        "multiple": "Un plan multi-cibles est chargé. Une nouvelle sélection crée un plan pour un seul objet.",
        "time_warning": "Vérifiez de nouveau la visibilité avant la planification.",
        "preview": "Aperçu de la sélection",
        "device_error": "Impossible de lire les paramètres actuels. Réessayez.",
    },
}


def valid_coordinates(ra, dec):

    try:
        ra = float(ra)
        dec = float(dec)

    except (TypeError, ValueError):
        return None

    if not math.isfinite(ra) or not math.isfinite(dec):
        return None

    if not 0 <= ra < 24:
        return None

    if not -90 <= dec <= 90:
        return None

    return ra, dec


def normalize_catalogue_id(value):

    return "".join(
        str(value or "").upper().split()
    )


def coordinates_match(first, second):

    if first is None or second is None:
        return False

    return (
        math.isclose(
            first[0], second[0],
            rel_tol=0,
            abs_tol=1e-8,
        )
        and math.isclose(
            first[1], second[1],
            rel_tol=0,
            abs_tol=1e-8,
        )
    )


def resolve_catalogue_id(
    target_id,
    coordinates,
    target_name="",
):

    if coordinates is None:
        return None

    normalized = normalize_catalogue_id(target_id)

    for key, entry in TARGETS.items():

        if not coordinates_match(
            coordinates,
            (entry["ra"], entry["dec"]),
        ):
            continue

        if normalized:

            if normalized == normalize_catalogue_id(key):
                return key

            continue

        names = {
            key.casefold(),
            entry["en"].casefold(),
            entry["nl"].casefold(),
            entry["fr"].casefold(),
        }

        names.update({
            f'{entry["en"]} ({key})'.casefold(),
            f'{entry["nl"]} ({key})'.casefold(),
            f'{entry["fr"]} ({key})'.casefold(),
        })

        if str(target_name).strip().casefold() in names:
            return key

    return None


def resolve_loaded_target(query):

    if query.get("targets"):
        return None

    coordinates = valid_coordinates(
        query.get("ra"),
        query.get("dec"),
    )

    if coordinates is None:
        return None

    name = str(
        query.get("name") or ""
    ).strip()

    target_id = resolve_catalogue_id(
        query.get("id"),
        coordinates,
        name,
    )

    if not name:

        if target_id:
            name = TARGETS[target_id]["en"]

        else:
            name = (
                f"RA {coordinates[0]:.4f}, "
                f"Dec {coordinates[1]:.4f}"
            )

    return {
        "id": target_id,
        "name": name,
        "ra": coordinates[0],
        "dec": coordinates[1],
    }


def same_target(
    loaded,
    target_id,
    name,
    coordinates,
):

    if loaded is None:
        return False

    if not coordinates_match(
        coordinates,
        (loaded["ra"], loaded["dec"]),
    ):
        return False

    if loaded["id"] or target_id:

        return bool(
            loaded["id"]
            and target_id
            and loaded["id"] == target_id
        )

    return (
        str(name).strip().casefold()
        == loaded["name"].strip().casefold()
    )


def valid_location(latitude, longitude):

    try:
        latitude = float(latitude)
        longitude = float(longitude)

    except (TypeError, ValueError):
        return None

    if not math.isfinite(latitude):
        return None

    if not math.isfinite(longitude):
        return None

    if not -90 <= latitude <= 90:
        return None

    if not -180 <= longitude <= 180:
        return None

    return latitude, longitude


def valid_window(start, end):

    if not start or not end:
        return False

    try:

        first = datetime.fromisoformat(
            str(start).replace("Z", "+00:00")
        )

        last = datetime.fromisoformat(
            str(end).replace("Z", "+00:00")
        )

        return (
            first.tzinfo is not None
            and last.tzinfo is not None
            and last > first
        )

    except (TypeError, ValueError):
        return False


def navigation_context(
    query,
    preserve_window=False,
):

    params = {}

    site = str(
        query.get("site") or ""
    ).strip()

    location = valid_location(
        query.get("lat"),
        query.get("lon"),
    )

    if site:
        params["site"] = site

        # present but empty: without the horizon of a spot
        if query.get("spot") is not None:
            params["spot"] = str(query["spot"])

    if location is not None:
        params["lat"] = location[0]
        params["lon"] = location[1]

    day = query.get("date")

    if day:

        try:
            params["date"] = date.fromisoformat(
                str(day)
            ).isoformat()

        except ValueError:
            pass

    if preserve_window and valid_window(
        query.get("start"),
        query.get("end"),
    ):

        params["start"] = query["start"]
        params["end"] = query["end"]

    return params



RECALC_LABELS = {
    "en": {
        "title": "Updated observation window",
        "full": "Full visibility",
        "optimal": "Optimal capture",
        "missing": "Select an observation site and date in the observation planner to calculate visibility.",
        "unavailable": "No suitable observation window for this target and night.",
        "limited": "Limited astronomical visibility",
        "good": "Good astronomical visibility",
        "none": "No low-impact Moonlight window",
        "moon_error": "Moonlight assessment unavailable",
        "context_changed": "Observation context changed. Review the recalculated window and click again.",
        "expired": "The observation window has expired. Review the updated recommendation.",
        "error": "Visibility could not be calculated.",
        "manual": "Manual planning remains available without a calculated visibility window.",
        "full_choice": "Full window",
        "optimal_choice": "Optimal window",
        "low": "Low Moonlight impact",
        "moderate": "Moderate Moonlight impact",
        "high": "High Moonlight impact",
        "estimate": "Estimated visibility and Moonlight impact; not a weather forecast.",
        "manual_only": "No calculated time window will be transferred.",
    },

    "nl": {
        "title": "Herberekende opnameperiode",
        "full": "Volledige zichtbaarheid",
        "optimal": "Optimale opname",
        "missing": "Selecteer een observatielocatie en datum in de observatieplanner om de zichtbaarheid te berekenen.",
        "unavailable": "Geen geschikt tijdslot voor dit object en deze nacht.",
        "limited": "Beperkte astronomische zichtbaarheid",
        "good": "Goede astronomische zichtbaarheid",
        "none": "Geen gunstig maanlichttijdslot",
        "moon_error": "Maanlichtbeoordeling niet beschikbaar",
        "context_changed": "Observatiegegevens gewijzigd. Controleer de nieuwe periode en klik opnieuw.",
        "expired": "Het tijdslot is verstreken. Controleer de nieuwe aanbeveling.",
        "error": "Zichtbaarheid kon niet worden berekend.",
        "manual": "Handmatige planning blijft mogelijk zonder berekend zichtbaarheidstijdslot.",
        "full_choice": "Volledig tijdslot",
        "optimal_choice": "Optimaal tijdslot",
        "low": "Lage invloed maanlicht",
        "moderate": "Matige invloed maanlicht",
        "high": "Hoge invloed maanlicht",
        "estimate": "Geschatte zichtbaarheid en maanlichtinvloed; geen weersvoorspelling.",
        "manual_only": "Er wordt geen berekend tijdslot overgenomen.",
    },

    "fr": {
        "title": "Créneau d'observation recalculé",
        "full": "Visibilité complète",
        "optimal": "Capture optimale",
        "missing": "Sélectionnez un site et une date dans le planificateur d'observation.",
        "unavailable": "Aucun créneau adapté pour cet objet et cette nuit.",
        "limited": "Visibilité astronomique limitée",
        "good": "Bonne visibilité astronomique",
        "none": "Aucun créneau à faible influence lunaire",
        "moon_error": "Évaluation lunaire indisponible",
        "context_changed": "Contexte modifié. Vérifiez le nouveau créneau et cliquez de nouveau.",
        "expired": "Le créneau est expiré. Vérifiez la nouvelle recommandation.",
        "error": "Calcul de visibilité impossible.",
        "manual": "La planification manuelle reste disponible.",
        "full_choice": "Créneau complet",
        "optimal_choice": "Créneau optimal",
        "low": "Faible influence lunaire",
        "moderate": "Influence lunaire modérée",
        "high": "Forte influence lunaire",
        "estimate": "Estimation astronomique, sans prévision météorologique.",
        "manual_only": "Aucun créneau calculé ne sera transféré.",
    },
}


def render_recalculated_visibility(
    result,
    context,
    language,
    on_choice,
    *,
    coordinates,
):

    labels = RECALC_LABELS.get(
        language,
        RECALC_LABELS["en"],
    )

    with ui.element("div").classes(
        "ads-recalc-panel w-full"
    ):

        ui.label(
            labels["title"]
        ).classes("ads-recalc-title")

        status = result["status"]

        if status == "missing_context":

            ui.label(
                labels["missing"]
            ).classes("ads-recalc-caption")

            return

        if status == "error":

            ui.label(
                labels["error"]
            ).classes(
                "ads-recalc-status is-unavailable"
            )

            return

        ui.label(
            context["site"]
            + (f" - {result['spot']}" if result.get("spot") else "")
            + " | "
            + context["date"].strftime("%d/%m/%Y")
        ).classes("ads-recalc-caption")

        if not result.get("full"):

            ui.label(
                labels["unavailable"]
            ).classes(
                "ads-recalc-status is-unavailable"
            )

            ui.label(
                labels["manual"]
            ).classes("ads-recalc-caption")

            return

        ui.label(
            labels.get(status, status)
        ).classes(
            f"ads-recalc-status is-{status}"
        )

        full = result["full"]
        optimal = result.get("optimal")

        with ui.element("div").classes(
            "ads-recalc-window-grid"
        ):

            with ui.column().classes(
                "ads-recalc-window-cell"
            ):

                ui.label(
                    labels["full"]
                ).classes("ads-recalc-caption")

                formatted = format_window(
                    full,
                    context["timezone"],
                )

                ui.label(
                    formatted["duration"]
                ).classes("ads-recalc-duration")

                ui.label(
                    formatted["time"]
                ).classes("ads-recalc-caption")

            with ui.column().classes(
                "ads-recalc-window-cell"
            ):

                ui.label(
                    labels["optimal"]
                ).classes("ads-recalc-caption")

                if optimal:

                    formatted = format_window(
                        optimal,
                        context["timezone"],
                    )

                    ui.label(
                        formatted["duration"]
                    ).classes(
                        "ads-recalc-duration is-optimal"
                    )

                    ui.label(
                        formatted["time"]
                    ).classes("ads-recalc-caption")

                else:

                    ui.label(
                        labels["none"]
                        if result["moon_available"]
                        else labels["moon_error"]
                    ).classes("ads-recalc-caption")

        if result.get("moon_impact"):

            impact = result["moon_impact"]

            ui.label(
                labels[impact]
            ).classes(
                f"ads-recalc-impact is-{impact}"
            )

        different = bool(
            optimal
            and (
                optimal["start"] != full["start"]
                or optimal["end"] != full["end"]
            )
        )

        if different:

            choices = {
                "optimal": labels["optimal_choice"],
                "full": labels["full_choice"],
            }

            window_radio = ui.radio(
                choices,
                value="optimal",
            ).props("dense").classes(
                "ads-recalc-choice"
            )

            on_choice("optimal")

            window_radio.on_value_change(
                lambda event: on_choice(event.value)
            )

        else:

            on_choice("full")

        with ui.expansion(
            chart_text(language, "details"),
            icon="show_chart",
            value=False,
        ).classes("ads-recalc-details w-full"):

            render_altitude_chart(
                ra=coordinates[0],
                dec=coordinates[1],
                latitude=context["latitude"],
                longitude=context["longitude"],
                window=full,
                optimal=optimal,
                timezone_name=context["timezone"],
                language=language,
                spot=result.get("spot"),
                horizon=result.get("horizon"),
            )


# ADS shared catalogue V2.0.2B
CATALOGUE_LABELS = {
    "en": {"browse": "Browse full DSO catalogue", "error": "Could not open the DSO catalogue.",
           "invalid": "This catalogue object has invalid coordinates."},
    "nl": {"browse": "Volledige DSO-catalogus openen", "error": "De DSO-catalogus kon niet worden geopend.",
           "invalid": "Dit catalogusobject heeft ongeldige coördinaten."},
    "fr": {"browse": "Ouvrir le catalogue DSO complet", "error": "Impossible d'ouvrir le catalogue DSO.",
           "invalid": "Cet objet du catalogue a des coordonnées invalides."},
}


def resolve_shared_loaded_target(query, loaded, records):
    """Recognize a shared ID only with matching imported coordinates.

    Never silently replace a loaded centre or reuse its window for
    a different catalogue position. Ambiguous IDs remain manual.
    """
    if not loaded or loaded.get("id") or not query.get("id"):
        return None
    identifier = normalize_id(query["id"])
    coordinates = (loaded["ra"], loaded["dec"])
    matches = []
    for raw in records:
        if normalize_id(raw.get("designation")) != identifier:
            continue
        entry = adapt_entry(raw, TARGETS)
        if entry and coordinates_match(coordinates, (entry["ra"], entry["dec"])):
            matches.append(entry)
    return matches[0] if len(matches) == 1 else None


def shared_choice_key(entry):
    # Separate internal selector keys from public URL catalogue IDs.
    # Two positions with the same ID cannot overwrite each other's draft.
    return f"ads:dso:{entry['id']}:{entry['ra']!r}:{entry['dec']!r}"


def build_target_selector(
    *,
    dwarf_uid: str = "",
    current_page: str = "target",
    query: Mapping | None = None,
) -> None:

    query = dict(query or {})

    language = get_language()

    labels = SYNC_LABELS.get(
        language,
        SYNC_LABELS["en"],
    )

    def label(key):
        return target_text(key)

    def sync(key):
        return labels[key]

    options = {
        key: f"{value.get(language, value['en'])} ({key})"
        for key, value in TARGETS.items()
    }

    loaded = resolve_loaded_target(query)
    full_entries = {}  # Per NiceGUI client, never global catalogue state.
    catalogue_labels = CATALOGUE_LABELS.get(language, CATALOGUE_LABELS["en"])

    def register_full_choice(entry):
        key = shared_choice_key(entry)
        if key not in full_entries:
            full_entries[key] = entry
            options[key] = f"{entry.get(language, entry['en'])} ({entry['designation']})"
        return key

    initial_id = loaded["id"] if loaded else None
    if loaded and not initial_id and query.get("id"):
        try:
            from components.dso_catalog import load_catalog

            shared = resolve_shared_loaded_target(query, loaded, load_catalog())
            if shared:
                initial_id = register_full_choice(shared)
                loaded["id"] = shared["id"]
        except Exception:
            # Imported coordinates remain usable if a catalogue is unavailable.
            logging.getLogger(__name__).exception("ADS: could not resolve imported catalogue target")

    initial_name = (
        options[initial_id]
        if initial_id
        else loaded["name"] if loaded else ""
    )

    initial_ra = loaded["ra"] if loaded else None
    initial_dec = loaded["dec"] if loaded else None

    restoring = False

    recalculation = {
        "query": dict(query),
        "context": None,
        "result": None,
        "key": None,
        "preference": "optimal",
    }

    recalc_labels = RECALC_LABELS.get(
        language,
        RECALC_LABELS["en"],
    )

    with ui.card().classes(
        "ads-target-selector ads-target-sync w-full"
    ):

        ui.label(label("title")).classes(
            "ads-target-selector-title"
        )

        ui.label(label("help")).classes(
            "ads-target-selector-help"
        )

        if loaded:

            with ui.element("div").classes(
                "ads-target-active-summary"
            ):

                ui.label(sync("active")).classes(
                    "ads-target-sync-caption"
                )

                ui.label(initial_name).classes(
                    "ads-target-sync-name"
                )

                ui.label(
                    f'RA {loaded["ra"]:.4f} h | '
                    f'Dec {loaded["dec"]:.4f} deg'
                ).classes("ads-target-selector-help")

        elif query.get("targets"):

            ui.label(sync("multiple")).classes(
                "ads-target-sync-warning"
            )

        object_select = ui.select(
            options=options,
            value=initial_id,
            label=label("choose"),
            with_input=True,
            clearable=True,
        ).props("outlined dense").classes("w-full")

        catalogue_button = ui.button(
            catalogue_labels["browse"], icon="search",
        ).props("outline no-caps").classes("w-full")

        preview = ui.column().classes(
            "ads-target-preview w-full gap-2"
        )

        with ui.expansion(
            label("advanced"),
            icon="tune",
            value=bool(loaded and not initial_id),
        ).classes("w-full") as advanced:

            name = ui.input(
                label=label("name"),
                value=initial_name,
            ).props("outlined dense").classes("w-full")

            with ui.element("div").classes(
                "ads-target-coordinate-grid"
            ):

                ra = ui.number(
                    label=label("ra"),
                    value=initial_ra,
                    min=0,
                    max=24,
                    step=0.0001,
                ).props("outlined dense").classes("w-full")

                dec = ui.number(
                    label=label("dec"),
                    value=initial_dec,
                    min=-90,
                    max=90,
                    step=0.0001,
                ).props("outlined dense").classes("w-full")

            ui.label(label("range")).classes(
                "ads-target-selector-help"
            )

        recalc_panel = ui.column().classes(
            "ads-recalc-container w-full gap-1"
        )

        def set_recalc_preference(value):

            if value in ("optimal", "full"):
                recalculation["preference"] = value

        def recalc_key(
            target_name,
            coordinates,
            context,
        ):

            return (
                str(target_name),
                tuple(coordinates),
                context_signature(context),
            )

        def refresh_visibility(
            target_name,
            coordinates,
            effective_query=None,
        ):

            if effective_query is not None:

                recalculation["query"] = dict(
                    effective_query
                )

            recalc_panel.clear()

            recalculation["context"] = None
            recalculation["result"] = None
            recalculation["key"] = None
            recalculation["preference"] = "optimal"

            if coordinates is None or not target_name:
                return

            context = resolve_observation_context(
                recalculation["query"]
            )

            key = recalc_key(
                target_name,
                coordinates,
                context,
            )

            try:

                result = calculate_target_visibility(
                    target_name,
                    coordinates[0],
                    coordinates[1],
                    context,
                )

            except Exception:

                result = {
                    "status": "error",
                    "full": None,
                    "optimal": None,
                    "moon_available": False,
                }

            recalculation["context"] = context
            recalculation["result"] = result
            recalculation["key"] = key

            with recalc_panel:

                render_recalculated_visibility(
                    result,
                    context,
                    language,
                    set_recalc_preference,
                    coordinates=coordinates,
                )

        def selected_catalogue_id():

            key = object_select.value

            if key in full_entries:
                entry = full_entries[key]
                coordinates = valid_coordinates(ra.value, dec.value)
                if (str(name.value or "").strip() == options[key]
                        and coordinates_match(coordinates, (entry["ra"], entry["dec"]))):
                    return entry["id"]
                return None

            if key not in TARGETS:
                return None

            coordinates = valid_coordinates(
                ra.value, dec.value
            )

            return resolve_catalogue_id(
                key,
                coordinates,
                name.value,
            ) if str(name.value or "").strip() == options[key] else None

        def refresh_preview():

            if restoring:
                return

            coordinates = valid_coordinates(
                ra.value,
                dec.value,
            )

            target_name = str(
                name.value or ""
            ).strip()

            key = selected_catalogue_id()

            preview.clear()
            recalc_panel.clear()

            recalculation["result"] = None
            recalculation["key"] = None

            if coordinates is None or not target_name:
                return

            unchanged = same_target(
                loaded,
                key,
                target_name,
                coordinates,
            )

            full_entry = full_entries.get(object_select.value) if key else None
            # Preserve curated images; allow explicitly credited catalogue images.
            image_key = next((k for k in TARGETS if normalize_id(k) == normalize_id(key)), None) if key else None
            if not image_key and key:
                image_key = registered_target_image_key(key)
            thumbnail = target_thumbnail(image_key) if image_key else None
            credit = target_credit(image_key) if image_key else {}

            with preview:

                ui.label(
                    sync("preview")
                    if unchanged else sync("draft")
                ).classes("ads-target-sync-caption")

                with ui.element("div").classes(
                    "ads-target-preview-grid"
                ):

                    with ui.element("div").classes(
                        "ads-target-preview-frame"
                    ):

                        if thumbnail:

                            ui.image(
                                thumbnail
                            ).props(
                                "fit=contain ratio=1.333333"
                            ).classes(
                                "ads-target-preview-image"
                            )

                        else:

                            with ui.column().classes(
                                "ads-target-preview-placeholder"
                            ):

                                ui.icon("auto_awesome")

                                ui.label(
                                    sync("missing")
                                )

                    with ui.column().classes(
                        "ads-target-preview-identity"
                    ):

                        ui.label(
                            target_name
                        ).classes("ads-target-sync-name")

                        ui.label(
                            key or sync("custom")
                        ).classes("ads-target-selector-help")

                        ui.label(
                            f"RA {coordinates[0]:.4f} h"
                        ).classes("ads-target-selector-help")

                        ui.label(
                            f"Dec {coordinates[1]:.4f} deg"
                        ).classes("ads-target-selector-help")

                        ui.label(
                            sync("same")
                            if unchanged
                            else sync("changed")
                        ).classes(
                            "ads-target-sync-status "
                            + (
                                "is-synchronized"
                                if unchanged
                                else "is-draft"
                            )
                        )

                if full_entry:
                    from components.i18n import t

                    with ui.row().classes("w-full gap-2"):
                        for field, translation in (
                            ("type", "catalog_col_type"),
                            ("constellation", "catalog_col_constellation"),
                            ("magnitude", "catalog_col_mag"),
                            ("size", "catalog_col_size"),
                        ):
                            value = full_entry.get(field)
                            if value is not None and value != "":
                                ui.label(f"{t(translation)}: {value}").classes("ads-target-selector-help")

                if thumbnail:

                    ui.label(
                        sync("reference")
                    ).classes("ads-target-sync-caption")

                    with ui.row().classes(
                        "ads-target-preview-credit w-full"
                    ):

                        if credit.get("source"):

                            ui.link(
                                credit.get(
                                    "file",
                                    sync("reference"),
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
                            ui.label(credit["modifications"])

                has_window = bool(
                    query.get("start")
                    or query.get("end")
                )

                if has_window:

                    preserve = (
                        unchanged
                        and valid_window(
                            query.get("start"),
                            query.get("end"),
                        )
                    )

                    ui.label(
                        sync("preserve")
                        if preserve else sync("discard")
                    ).classes(
                        "ads-target-sync-note "
                        + (
                            "is-synchronized"
                            if preserve else "is-draft"
                        )
                    )

            # Keep the existing loaded time window intact.
            # A newly selected target gets its own calculation.

            if not unchanged:

                refresh_visibility(
                    target_name,
                    coordinates,
                )

        def update_target(event):

            nonlocal restoring

            if restoring:
                return

            restoring = True

            try:

                key = event.value

                entry = full_entries.get(key) or TARGETS.get(key)
                if entry is None:

                    name.value = ""
                    ra.value = None
                    dec.value = None

                else:

                    name.value = options[key]
                    ra.value = entry["ra"]
                    dec.value = entry["dec"]

            finally:

                restoring = False

            refresh_preview()

        def restore_loaded():

            nonlocal restoring

            if loaded is None:
                return

            restoring = True

            try:

                object_select.value = initial_id
                name.value = initial_name
                ra.value = initial_ra
                dec.value = initial_dec

            finally:

                restoring = False

            refresh_preview()

        async def browse_full_catalogue():
            from components.target_planner import open_catalog_dialog
            from zoneinfo import ZoneInfo
            from datetime import timedelta

            effective = dict(query)
            if current_page == "mosaic":
                # Use current browser settings, not the original URL's site.
                for field in ("site", "lat", "lon", "date", "spot"):
                    effective.pop(field, None)
                try:
                    live = await ui.run_javascript("""
                        (() => {
                            const read = id => document.getElementById(id)?.value ?? '';
                            const start = new Date(read('mpObservationDate') + 'T' + read('startTime'));
                            return {site: read('siteSelect'), lat: read('lat'), lon: read('lon'),
                                    date: read('mpObservationDate'),
                                    start: Number.isFinite(start.getTime()) ? start.toISOString() : ''};
                        })()
                    """, timeout=5.0)
                    if isinstance(live, dict):
                        effective.update({k: live.get(k) for k in ("site", "lat", "lon", "date")})
                        context = resolve_observation_context(effective)
                        if context and live.get("start"):
                            start = datetime.fromisoformat(live["start"].replace("Z", "+00:00"))
                            local = start.astimezone(ZoneInfo(context["timezone"]))
                            day = local.date() - timedelta(days=1) if local.hour < 12 else local.date()
                            effective["date"] = day.isoformat()
                except Exception:
                    # No location filter is preferable to a stale site/date.
                    for field in ("site", "lat", "lon", "date"):
                        effective.pop(field, None)
                    logging.getLogger(__name__).exception("ADS: could not read current mosaic context")

            context = resolve_observation_context(effective)
            location = (context["latitude"], context["longitude"]) if context else None
            zone = ZoneInfo(context["timezone"]) if context else None
            night = datetime.combine(context["date"], datetime.min.time()) if context else datetime.now()

            def pick(raw):
                nonlocal restoring
                entry = adapt_entry(raw, TARGETS)
                if entry is None:
                    ui.notify(catalogue_labels["invalid"], type="warning")
                    return
                restoring = True
                try:
                    if raw.get("_recentOnly"):
                        # A history-only target is not a shared catalogue ID.
                        object_select.value = None
                        name.value = entry.get(language, entry["en"])
                    else:
                        key = register_full_choice(entry)
                        object_select.set_options(dict(options), value=key)
                        object_select.value = key
                        name.value = options[key]
                    ra.value = entry["ra"]
                    dec.value = entry["dec"]
                    recalculation["query"] = dict(effective)
                finally:
                    restoring = False
                refresh_preview()

            try:
                open_catalog_dialog(None, pick, lambda: night, tz=zone,
                                    location_override=location)
            except Exception:
                logging.getLogger(__name__).exception("ADS: could not open DSO catalogue")
                ui.notify(catalogue_labels["error"], type="warning")

        catalogue_button.on("click", browse_full_catalogue)

        object_select.on_value_change(
            update_target
        )

        name.on_value_change(
            lambda _: refresh_preview()
        )

        ra.on_value_change(
            lambda _: refresh_preview()
        )

        dec.on_value_change(
            lambda _: refresh_preview()
        )

        if loaded:

            ui.button(
                sync("reset"),
                icon="restart_alt",
                on_click=restore_loaded,
            ).props("flat no-caps")

        refresh_preview()

        async def open_planner(route):

            target_name = str(
                name.value or ""
            ).strip()

            coordinates = valid_coordinates(
                ra.value,
                dec.value,
            )

            if not target_name or coordinates is None:

                ui.notify(
                    label("invalid"),
                    type="warning",
                )

                return

            target_id = selected_catalogue_id()

            unchanged = same_target(
                loaded,
                target_id,
                target_name,
                coordinates,
            )

            effective_query = dict(query)

            effective_dwarf = str(
                dwarf_uid
                or query.get("dwarf_uid")
                or ""
            )

            preserve_window = unchanged

            # Read the current Mosaic Planner controls.
            # A changed location or centre invalidates the
            # original visibility recommendation.

            if current_page == "mosaic":

                try:

                    live = await ui.run_javascript("""
                        (() => {
                            const read = id =>
                                document.getElementById(id)?.value ?? '';

                            const browserDate = new Date(
                                read('mpObservationDate')
                                + 'T' + read('startTime')
                            );

                            const finish = new Date(
                                read('mpFinish')
                            );

                            return {
                                dwarf: read('dwarfSelect'),
                                site: read('siteSelect'),
                                spot: read('spotSelect'),
                                lat: read('lat'),
                                lon: read('lon'),
                                ra: read('centerRa'),
                                dec: read('centerDec'),
                                date: read('mpObservationDate'),
                                start: Number.isFinite(
                                    browserDate.getTime()
                                ) ? browserDate.toISOString() : '',
                                end: Number.isFinite(
                                    finish.getTime()
                                ) ? finish.toISOString() : '',
                            };
                        })()
                    """, timeout=5.0)

                except Exception:

                    ui.notify(
                        sync("device_error"),
                        type="warning",
                    )

                    return

                if not isinstance(live, dict):

                    ui.notify(
                        sync("device_error"),
                        type="warning",
                    )

                    return

                effective_dwarf = str(
                    live.get("dwarf") or ""
                )

                original_location = valid_location(
                    query.get("lat"),
                    query.get("lon"),
                )

                live_location = valid_location(
                    live.get("lat"),
                    live.get("lon"),
                )

                original_center = (
                    (loaded["ra"], loaded["dec"])
                    if loaded else None
                )

                live_center = valid_coordinates(
                    live.get("ra"),
                    live.get("dec"),
                )

                def same_instant(first, second):

                    if not first or not second:
                        return False

                    try:

                        a = datetime.fromisoformat(
                            str(first).replace("Z", "+00:00")
                        )

                        b = datetime.fromisoformat(
                            str(second).replace("Z", "+00:00")
                        )

                        return (
                            a.tzinfo is not None
                            and b.tzinfo is not None
                            and a == b
                        )

                    except (TypeError, ValueError):
                        return False

                preserve_window = (
                    preserve_window
                    and original_location is not None
                    and live_location is not None
                    and coordinates_match(
                        original_location,
                        live_location,
                    )
                    and coordinates_match(
                        original_center,
                        live_center,
                    )
                    and str(query.get("site") or "")
                        == str(live.get("site") or "")
                    and str(query.get("spot") or "")
                        == str(live.get("spot") or "")
                    and same_instant(
                        query.get("start"),
                        live.get("start"),
                    )
                    and same_instant(
                        query.get("end"),
                        live.get("end"),
                    )
                )

                for field in ("site", "lat", "lon", "spot"):
                    effective_query.pop(field, None)

                if live_location is not None:

                    effective_query["lat"] = live_location[0]
                    effective_query["lon"] = live_location[1]

                    if live.get("site"):
                        effective_query["site"] = live["site"]

                        if spots_of_site(live["site"]):
                            effective_query["spot"] = str(
                                live.get("spot") or ""
                            )

                # Keep the imported observation-night date.
                # A start after midnight may belong to the
                # preceding evening's observation night.

                # If the start instant was edited, derive
                # the observation-night date in the saved
                # site's timezone.

                if (
                    not effective_query.get("date")
                    or not same_instant(
                        query.get("start"),
                        live.get("start"),
                    )
                ):

                    effective_query["date"] = live.get("date")

                    try:

                        from zoneinfo import ZoneInfo
                        from datetime import timedelta

                        live_context = resolve_observation_context(
                            effective_query
                        )

                        if live_context and live.get("start"):

                            local_start = datetime.fromisoformat(
                                live["start"].replace(
                                    "Z", "+00:00"
                                )
                            ).astimezone(
                                ZoneInfo(
                                    live_context["timezone"]
                                )
                            )

                            observation_day = local_start.date()

                            if local_start.hour < 12:

                                observation_day -= timedelta(
                                    days=1
                                )

                            effective_query["date"] = (
                                observation_day.isoformat()
                            )

                    except (TypeError, ValueError, KeyError):
                        pass

            params = navigation_context(
                effective_query,
                preserve_window=preserve_window,
            )

            if not preserve_window:

                context = resolve_observation_context(
                    effective_query
                )

                expected_key = recalc_key(
                    target_name,
                    coordinates,
                    context,
                )

                # Never use a preview calculated for a different
                # site, date or target.

                if recalculation["key"] != expected_key:

                    refresh_visibility(
                        target_name,
                        coordinates,
                        effective_query,
                    )

                    if context is not None:

                        ui.notify(
                            recalc_labels["context_changed"],
                            type="info",
                        )

                        return

                result = recalculation["result"] or {}

                chosen = choose_capture_window(
                    result,
                    recalculation["preference"],
                )

                if chosen:

                    new_window = window_parameters(
                        chosen
                    )

                    if not new_window:

                        refresh_visibility(
                            target_name,
                            coordinates,
                            effective_query,
                        )

                        ui.notify(
                            recalc_labels["expired"],
                            type="warning",
                        )

                        return

                    params.update(new_window)

                    # the window is the one of this spot
                    if result.get("spot"):
                        params["spot"] = result["spot"]

                else:

                    ui.notify(
                        recalc_labels["manual_only"],
                        type="warning",
                    )

            params.update({
                "name": target_name,
                "ra": coordinates[0],
                "dec": coordinates[1],
            })

            if target_id:
                params["id"] = target_id

            if effective_dwarf:
                params["dwarf_uid"] = effective_dwarf

            if query.get("lang"):
                params["lang"] = query["lang"]

            if (
                not preserve_window
                and "start" not in params
                and (
                    query.get("start")
                    or query.get("end")
                )
            ):

                ui.notify(
                    sync("time_warning"),
                    type="warning",
                )

            ui.navigate.to(
                route + "?" + urlencode(params)
            )

        with ui.element("div").classes(
            "ads-target-choice-grid"
        ):

            with ui.column().classes("w-full gap-1"):

                async def open_regular():
                    await open_planner("/plan-target")

                ui.button(
                    label("regular"),
                    icon="center_focus_strong",
                    on_click=open_regular,
                ).props("outline no-caps").classes(
                    "ads-target-choice w-full"
                )

                ui.label(
                    label("regular_hint")
                ).classes(
                    "ads-target-selector-help"
                )

            with ui.column().classes("w-full gap-1"):

                async def open_mosaic():
                    await open_planner("/mosaic-planner")

                ui.button(
                    label("mosaic"),
                    icon="grid_view",
                    on_click=open_mosaic,
                ).props("outline no-caps").classes(
                    "ads-target-choice w-full"
                )

                ui.label(
                    label("mosaic_hint")
                ).classes(
                    "ads-target-selector-help"
                )

        ui.label(label("notice")).classes(
            "ads-target-selector-help"
        )
