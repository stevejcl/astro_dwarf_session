
"""Offline astronomical visibility estimates.

Coordinates: RA in decimal hours, Dec in decimal degrees.
Longitude is positive eastward.
All calculations use timezone-aware datetimes.
"""

from __future__ import annotations

import math

from datetime import (
    date,
    datetime,
    time,
    timedelta,
    timezone,
)

from zoneinfo import ZoneInfo

from spot_registry import horizon_at


UTC = timezone.utc

MIN_ALTITUDE = 25.0
SUN_LIMIT = -18.0

STEP_MINUTES = 5
MIN_WINDOW_MINUTES = 15
GOOD_WINDOW_MINUTES = 60
GOOD_ALTITUDE = 40.0


def julian_date(moment: datetime) -> float:

    if moment.tzinfo is None:
        raise ValueError("Timezone-aware datetime required")

    return moment.timestamp() / 86400.0 + 2440587.5


def gmst_degrees(jd: float) -> float:

    t = (jd - 2451545.0) / 36525.0

    return (
        280.46061837
        + 360.98564736629 * (jd - 2451545.0)
        + 0.000387933 * t * t
        - t * t * t / 38710000.0
    ) % 360.0


def altitude(
    ra_hours: float,
    dec_degrees: float,
    latitude: float,
    longitude: float,
    moment: datetime,
) -> float:

    lst = (
        gmst_degrees(julian_date(moment))
        + longitude
    ) % 360.0

    ha = math.radians(
        (lst - ra_hours * 15.0 + 180.0)
        % 360.0 - 180.0
    )

    dec = math.radians(dec_degrees)
    lat = math.radians(latitude)

    sin_alt = (
        math.sin(dec) * math.sin(lat)
        + math.cos(dec) * math.cos(lat)
        * math.cos(ha)
    )

    return math.degrees(
        math.asin(max(-1.0, min(1.0, sin_alt)))
    )


def azimuth(
    ra_hours: float,
    dec_degrees: float,
    latitude: float,
    longitude: float,
    moment: datetime,
) -> float:
    """Direction of the target, 0 = North, 90 = East."""

    ha = math.radians(
        gmst_degrees(julian_date(moment))
        + longitude
        - ra_hours * 15.0
    )

    dec = math.radians(dec_degrees)
    lat = math.radians(latitude)

    return math.degrees(
        math.atan2(
            -math.cos(dec) * math.sin(ha),
            math.sin(dec) * math.cos(lat)
            - math.cos(dec) * math.sin(lat) * math.cos(ha),
        )
    ) % 360.0


def sun_equatorial(moment: datetime):

    d = julian_date(moment) - 2451545.0

    g = math.radians(
        357.529 + 0.98560028 * d
    )

    q = 280.459 + 0.98564736 * d

    longitude = math.radians(
        q + 1.915 * math.sin(g)
        + 0.020 * math.sin(2.0 * g)
    )

    obliquity = math.radians(
        23.439 - 0.00000036 * d
    )

    ra = math.atan2(
        math.cos(obliquity) * math.sin(longitude),
        math.cos(longitude),
    )

    dec = math.asin(
        math.sin(obliquity) * math.sin(longitude)
    )

    return (
        (math.degrees(ra) / 15.0) % 24.0,
        math.degrees(dec),
    )


def sun_altitude(
    moment: datetime,
    latitude: float,
    longitude: float,
) -> float:

    ra, dec = sun_equatorial(moment)

    return altitude(
        ra, dec,
        latitude, longitude,
        moment,
    )


def validate_site(latitude, longitude):

    lat = float(latitude)
    lon = float(longitude)

    if not math.isfinite(lat) or not -90 <= lat <= 90:
        raise ValueError("Invalid latitude")

    if not math.isfinite(lon) or not -180 <= lon <= 180:
        raise ValueError("Invalid longitude")

    return lat, lon


def evaluate_catalogue(
    catalogue: dict,
    latitude: float,
    longitude: float,
    observing_date: date,
    timezone_name: str,
    *,
    now: datetime | None = None,
    min_altitude: float = MIN_ALTITUDE,
    min_window_minutes: int = MIN_WINDOW_MINUTES,
    spots: list[tuple[str, list[float]]] | None = None,
) -> list[dict]:
    """Visibility of each target during one night.

    spots: the places of the site, as (name, horizon of 360 altitudes). A
    target is then visible only above both min_altitude and the horizon of
    the spot; the spot with the best window is kept ("spot", "horizon" of
    the row, None without spots or when no spot sees the target).
    """

    latitude, longitude = validate_site(
        latitude, longitude
    )

    if not math.isfinite(min_altitude) or not 0 <= min_altitude <= 90:
        raise ValueError("Invalid minimum altitude")
    if not isinstance(min_window_minutes, int) or not 15 <= min_window_minutes <= 720:
        raise ValueError("Invalid minimum duration")

    zone = ZoneInfo(timezone_name)

    # One observing night, from local noon until
    # the following local noon. UTC iteration avoids
    # duplicated or missing hours at DST changes.

    start = datetime.combine(
        observing_date,
        time(12, 0),
        tzinfo=zone,
    ).astimezone(UTC)

    end = datetime.combine(
        observing_date + timedelta(days=1),
        time(12, 0),
        tzinfo=zone,
    ).astimezone(UTC)

    now = now or datetime.now(UTC)

    if now.tzinfo is None:
        raise ValueError("Timezone-aware now required")

    # Leave preparation time for the existing planner.
    earliest = max(
        start,
        now.astimezone(UTC) + timedelta(minutes=10),
    )

    step = timedelta(minutes=STEP_MINUTES)

    samples = []
    moment = start

    while moment <= end:

        if (
            moment >= earliest
            and sun_altitude(
                moment, latitude, longitude
            ) <= SUN_LIMIT
        ):
            samples.append(moment)

        moment += step

    results = []

    for key, target in catalogue.items():

        track = []

        for moment in samples:
            alt = altitude(
                target["ra"], target["dec"],
                latitude, longitude, moment,
            )
            direction = (
                azimuth(
                    target["ra"], target["dec"],
                    latitude, longitude, moment,
                )
                if spots and alt >= min_altitude else None
            )
            track.append((moment, alt, direction))

        peak = max((alt for _, alt, _ in track), default=None)

        def find_windows(horizon):

            windows = []
            active = []
            previous = None

            for moment, alt, direction in track:

                if (
                    previous is not None
                    and moment - previous != step
                ):
                    finish_window(active, windows)

                if alt >= min_altitude and (
                    horizon is None
                    or alt >= horizon_at(horizon, direction)
                ):
                    active.append((moment, alt))
                else:
                    finish_window(active, windows)

                previous = moment

            finish_window(active, windows)

            return windows

        def finish_window(active, windows):

            if len(active) < 2:
                active.clear()
                return

            first = active[0][0]
            last = active[-1][0]

            minutes = (
                last - first
            ).total_seconds() / 60.0

            if minutes >= min_window_minutes:

                highest = max(
                    active, key=lambda item: item[1]
                )

                windows.append({
                    "start": first,
                    "end": last,
                    "minutes": int(minutes),
                    "peak_altitude": highest[1],
                    "peak_time": highest[0],
                })

            active.clear()

        def window_rank(window):
            return (
                window["minutes"] >= GOOD_WINDOW_MINUTES
                and window["peak_altitude"] >= GOOD_ALTITUDE,
                window["minutes"],
                window["peak_altitude"],
            )

        windows, best, spot, spot_horizon = [], None, None, None

        for name, horizon in spots or [(None, None)]:

            found = find_windows(horizon)
            candidate = max(found, key=window_rank, default=None)

            if candidate and (
                best is None
                or window_rank(candidate) > window_rank(best)
            ):
                windows, best = found, candidate
                spot, spot_horizon = name, horizon

        if not best:
            status = "unavailable"

        elif (
            best["minutes"] >= GOOD_WINDOW_MINUTES
            and best["peak_altitude"] >= GOOD_ALTITUDE
        ):
            status = "good"

        else:
            status = "limited"

        results.append({
            "id": key,
            "target": target,
            "status": status,
            "peak_altitude": peak,
            "best": best,
            "windows": windows,
            "spot": spot,
            "horizon": spot_horizon,
        })

    order = {
        "good": 0,
        "limited": 1,
        "unavailable": 2,
    }

    results.sort(
        key=lambda row: (
            order[row["status"]],
            -(row["best"]["minutes"] if row["best"] else 0),
            -(row["peak_altitude"] if row["peak_altitude"] is not None else -90),
        )
    )

    return results
