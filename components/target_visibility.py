
"""Recalculate one target using the shared astronomical modules."""

from __future__ import annotations

import math

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from components.astronomy_visibility import (
    evaluate_catalogue,
    validate_site,
)

from components.astronomy_moon import assess_window

from site_registry import list_site_entries
from spot_registry import list_spot_entries


def spots_of_site(site_name):
    """(name, horizon) of the places saved for this site."""

    return [
        (entry.name, entry.horizon)
        for entry in list_spot_entries(site_name)
        if len(entry.horizon) == 360
    ]


def chosen_spots(site_name, spot):
    """The spots to evaluate: all of them when nothing was chosen (None) or
    the spot no longer exists, none for "" (without horizon)."""

    spots = spots_of_site(site_name)

    if spot is None:
        return spots

    if not spot:
        return []

    return [item for item in spots if item[0] == spot] or spots


def resolve_observation_context(query):

    site_name = str(
        query.get("site") or ""
    ).strip()

    if not site_name:
        return None

    try:

        observing_date = date.fromisoformat(
            str(query.get("date") or "")
        )

    except ValueError:
        return None

    matches = [
        site
        for site in list_site_entries()
        if site.name == site_name
        and site.latitude is not None
        and site.longitude is not None
    ]

    if len(matches) != 1:
        return None

    site = matches[0]

    try:

        latitude, longitude = validate_site(
            site.latitude,
            site.longitude,
        )

        timezone_name = str(site.timezone)

        ZoneInfo(timezone_name)

        # Do not silently substitute a different location
        # for manually modified coordinates.

        raw_lat = query.get("lat")
        raw_lon = query.get("lon")

        if raw_lat is not None or raw_lon is not None:

            imported_lat, imported_lon = validate_site(
                raw_lat,
                raw_lon,
            )

            if not (
                math.isclose(
                    latitude,
                    imported_lat,
                    rel_tol=0,
                    abs_tol=0.00001,
                )
                and math.isclose(
                    longitude,
                    imported_lon,
                    rel_tol=0,
                    abs_tol=0.00001,
                )
            ):
                return None

    except (TypeError, ValueError, KeyError):
        return None

    return {
        "site": site_name,
        "latitude": latitude,
        "longitude": longitude,
        "date": observing_date,
        "timezone": timezone_name,
        "spots": chosen_spots(site_name, query.get("spot")),
    }


def context_signature(context):

    if context is None:
        return None

    return (
        context["site"],
        context["latitude"],
        context["longitude"],
        context["date"].isoformat(),
        context["timezone"],
        tuple(
            (name, tuple(horizon))
            for name, horizon in context["spots"]
        ),
    )


def calculate_target_visibility(
    target_name,
    ra,
    dec,
    context,
):

    if context is None:

        return {
            "status": "missing_context",
            "full": None,
            "optimal": None,
            "moon_available": False,
        }

    ra = float(ra)
    dec = float(dec)

    if not math.isfinite(ra) or not 0 <= ra < 24:
        raise ValueError("Invalid target RA")

    if not math.isfinite(dec) or not -90 <= dec <= 90:
        raise ValueError("Invalid target declination")

    catalogue = {
        "selected": {
            "en": target_name,
            "ra": ra,
            "dec": dec,
        }
    }

    rows = evaluate_catalogue(
        catalogue,
        context["latitude"],
        context["longitude"],
        context["date"],
        context["timezone"],
        spots=context["spots"],
    )

    row = rows[0]

    full = row.get("best")

    result = {
        "status": row["status"],
        "full": full,
        "optimal": None,
        "moon_available": False,
        "moon_impact": None,
        "peak_altitude": row.get("peak_altitude"),
        "spot": row["spot"],
        "horizon": row["horizon"],
    }

    if not full:
        return result

    try:

        moon = assess_window(
            ra,
            dec,
            context["latitude"],
            context["longitude"],
            full["start"],
            full["end"],
        )

        result["moon_available"] = True
        result["moon_impact"] = moon["impact"]

        optimal = moon.get("optimal")

        if optimal and (
            full["start"]
            <= optimal["start"]
            < optimal["end"]
            <= full["end"]
        ):

            result["optimal"] = optimal

    except (ValueError, TypeError, OverflowError):

        # A failed Moon assessment must not invalidate
        # otherwise valid astronomical visibility.

        pass

    return result


def choose_capture_window(result, preference):

    full = result.get("full")
    optimal = result.get("optimal")

    if not full:
        return None

    if preference == "optimal" and optimal:

        if (
            full["start"]
            <= optimal["start"]
            < optimal["end"]
            <= full["end"]
        ):
            return optimal

    return full


def window_parameters(window):

    if not window:
        return {}

    start = window["start"]
    end = window["end"]

    if start.tzinfo is None or end.tzinfo is None:
        return {}

    if end <= start:
        return {}

    if start <= datetime.now(timezone.utc):
        return {}

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
    }


def format_window(window, timezone_name):

    zone = ZoneInfo(timezone_name)

    start = window["start"].astimezone(zone)
    end = window["end"].astimezone(zone)

    hours, minutes = divmod(
        int(window["minutes"]),
        60,
    )

    duration = (
        f"{hours}h {minutes:02d}m"
        if hours else f"{minutes}m"
    )

    return {
        "duration": duration,
        "time": (
            start.strftime("%d/%m %H:%M")
            + " - "
            + end.strftime("%d/%m %H:%M %Z")
        ),
    }
