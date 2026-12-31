
"""Offline, approximate astronomical Moon calculations.

Lunar periodic terms, sea-level topocentric parallax and J2000
precession for catalogue separations; geometric altitude, no refraction.

Moonlight impact is a planning heuristic, not a calibrated
prediction of sky brightness or image quality.
"""

from __future__ import annotations

import math

from datetime import datetime, timedelta

from components.astronomy_visibility import (
    julian_date,
    gmst_degrees,
    altitude,
    sun_equatorial,
    validate_site,
)


def clamp(value, minimum=-1.0, maximum=1.0):

    return max(minimum, min(maximum, value))


def moon_equatorial(moment: datetime):

    d = julian_date(moment) - 2451545.0

    mean_longitude = 218.316 + 13.176396 * d

    mean_anomaly = math.radians(
        134.963 + 13.064993 * d
    )

    argument = math.radians(
        93.272 + 13.229350 * d
    )

    # Dominant lunar periodic terms (degrees), with mean elements of date.
    # See https://stjarnhimlen.se/comp/ppcomp.html, lunar perturbations.
    D = math.radians((297.850 + 12.190749 * d) % 360)
    M = math.radians((357.529 + 0.98560028 * d) % 360)
    m, F = mean_anomaly, argument
    sin, cos = math.sin, math.cos
    longitude_deg = (mean_longitude + 6.289*sin(m)
        + 1.274*sin(2*D-m) + 0.658*sin(2*D)
        + 0.214*sin(2*m) - 0.186*sin(M) - 0.114*sin(2*F)
        + 0.059*sin(2*D-2*m) + 0.057*sin(2*D-M-m)
        + 0.053*sin(2*D+m) + 0.046*sin(2*D-M)
        + 0.041*sin(M-m) - 0.035*sin(D)
        - 0.031*sin(M+m) - 0.015*sin(2*F-2*D)
        + 0.011*sin(2*D-4*m)) % 360
    latitude_deg = (5.128*sin(F) + 0.280*sin(m+F)
        + 0.277*sin(m-F) + 0.173*sin(2*D-F)
        + 0.055*sin(2*D-m+F) + 0.046*sin(2*D-m-F)
        + 0.033*sin(2*D+F) + 0.017*sin(2*m+F))
    distance_km = (385001 - 20905*cos(m) - 3699*cos(2*D-m)
        - 2956*cos(2*D) - 570*cos(2*m))

    longitude = math.radians(longitude_deg)
    latitude = math.radians(latitude_deg)

    obliquity = math.radians(
        23.439 - 0.00000036 * d
    )

    ra = math.atan2(
        math.sin(longitude) * math.cos(obliquity)
        - math.tan(latitude) * math.sin(obliquity),
        math.cos(longitude),
    )

    dec = math.asin(
        clamp(
            math.sin(latitude) * math.cos(obliquity)
            + math.cos(latitude)
            * math.sin(obliquity)
            * math.sin(longitude)
        )
    )

    return {
        "ra": (math.degrees(ra) / 15.0) % 24.0,
        "dec": math.degrees(dec),
        "longitude": longitude_deg,
        "distance_km": distance_km,
    }


def sun_longitude(moment: datetime):

    d = julian_date(moment) - 2451545.0

    g = math.radians(
        357.529 + 0.98560028 * d
    )

    q = 280.459 + 0.98564736 * d

    return (
        q
        + 1.915 * math.sin(g)
        + 0.020 * math.sin(2 * g)
    ) % 360


def angular_separation(
    first_ra,
    first_dec,
    second_ra,
    second_dec,
):

    ra1 = math.radians(first_ra * 15)
    ra2 = math.radians(second_ra * 15)

    dec1 = math.radians(first_dec)
    dec2 = math.radians(second_dec)

    cosine = (
        math.sin(dec1) * math.sin(dec2)
        + math.cos(dec1)
        * math.cos(dec2)
        * math.cos(ra1 - ra2)
    )

    return math.degrees(
        math.acos(clamp(cosine))
    )


def illumination_from_elongation(elongation):

    return 100.0 * (
        1.0 - math.cos(
            math.radians(elongation)
        )
    ) / 2.0


def phase_from_angle(angle):

    angle = angle % 360

    names = (
        "new",
        "waxing_crescent",
        "first_quarter",
        "waxing_gibbous",
        "full",
        "waning_gibbous",
        "last_quarter",
        "waning_crescent",
    )

    index = int(
        (angle + 22.5) // 45
    ) % 8

    return names[index]


def _topocentric(moment, moon, latitude, longitude):
    """Subtract the WGS84 sea-level observer vector, in mean equator of date."""
    phi = math.radians(latitude)
    theta = math.radians(gmst_degrees(julian_date(moment)) + longitude)
    a = 6378.137
    e2 = 0.00669437999014
    N = a / math.sqrt(1 - e2 * math.sin(phi)**2)
    ra = math.radians(moon["ra"] * 15)
    dec = math.radians(moon["dec"])
    r = moon["distance_km"]
    x = r*math.cos(dec)*math.cos(ra) - N*math.cos(phi)*math.cos(theta)
    y = r*math.cos(dec)*math.sin(ra) - N*math.cos(phi)*math.sin(theta)
    z = r*math.sin(dec) - N*(1-e2)*math.sin(phi)
    return math.atan2(y,x), math.atan2(z, math.hypot(x,y))


def _to_j2000(moment, ra, dec):
    """Inverse IAU 1976 precession: mean equator of date to J2000."""
    t = (julian_date(moment) - 2451545.0) / 36525
    zeta = math.radians((2306.2181*t + .30188*t*t + .017998*t**3)/3600)
    z = math.radians((2306.2181*t + 1.09468*t*t + .018203*t**3)/3600)
    theta = math.radians((2004.3109*t - .42665*t*t - .041833*t**3)/3600)
    A = math.cos(dec)*math.sin(ra-z)
    B = math.cos(dec)*math.cos(ra-z)
    C = math.sin(dec)
    x = math.cos(theta)*B + math.sin(theta)*C
    zz = -math.sin(theta)*B + math.cos(theta)*C
    return ((math.degrees(math.atan2(A,x)-zeta)/15)%24,
            math.degrees(math.atan2(zz,math.hypot(x,A))))


def moon_state(
    moment,
    latitude,
    longitude,
):

    latitude, longitude = validate_site(
        latitude,
        longitude,
    )

    moon = moon_equatorial(moment)

    solar_ra, solar_dec = sun_equatorial(moment)

    elongation = angular_separation(
        moon["ra"],
        moon["dec"],
        solar_ra,
        solar_dec,
    )

    illumination = illumination_from_elongation(
        elongation
    )

    phase_angle = (
        moon["longitude"]
        - sun_longitude(moment)
    ) % 360

    topo_ra, topo_dec = _topocentric(moment, moon, latitude, longitude)
    moon_altitude = altitude(
        (math.degrees(topo_ra)/15)%24, math.degrees(topo_dec),
        latitude, longitude, moment,
    )
    # Catalogue targets are J2000; keep separation in that frame.
    ra_j2000, dec_j2000 = _to_j2000(moment, topo_ra, topo_dec)
    return {
        **moon,
        "ra": ra_j2000,
        "dec": dec_j2000,
        "altitude": moon_altitude,
        "illumination": illumination,
        "phase": phase_from_angle(phase_angle),
        "phase_angle": phase_angle,
    }


def moonlight_score(
    illumination,
    moon_altitude,
    separation,
):

    if moon_altitude <= 0:
        return 0.0

    # Smooth planning heuristic.
    # Not a physical sky-brightness model.

    brightness = clamp(
        illumination / 100.0,
        0.0,
        1.0,
    )

    height_factor = math.sin(
        math.radians(
            clamp(moon_altitude, 0, 90)
        )
    )

    distance_factor = math.exp(
        -max(0.0, separation) / 60.0
    )

    score = (
        brightness
        * (0.35 + 0.65 * height_factor)
        * (0.35 + 0.65 * distance_factor)
    )

    return clamp(
        score * 100.0,
        0.0,
        100.0,
    )


def classify_impact(score):

    if score >= 45:
        return "high"

    if score >= 20:
        return "moderate"

    return "low"



OPTIMAL_MINUTES = 30


def build_moon_timeline(samples):
    """Build consecutive intervals from existing Moon samples.

    Each interval receives the worst estimated impact of
    its two endpoints. Adjacent intervals with identical
    classifications are merged.
    """

    if len(samples) < 2:
        return []

    segments = []

    for first, last in zip(samples, samples[1:]):

        start = first["time"]
        end = last["time"]

        if end <= start:
            raise ValueError("Moon samples must be chronological")

        score = max(
            first["score"],
            last["score"],
        )

        impact = classify_impact(score)

        if (
            segments
            and segments[-1]["impact"] == impact
            and segments[-1]["end"] == start
        ):

            segment = segments[-1]

            segment["end"] = end

            segment["max_score"] = max(
                segment["max_score"],
                score,
            )

        else:

            segments.append({
                "start": start,
                "end": end,
                "impact": impact,
                "max_score": score,
            })

    for segment in segments:

        segment["minutes"] = int(
            (
                segment["end"]
                - segment["start"]
            ).total_seconds() // 60
        )

    return segments


def find_optimal_window(
    segments,
    samples,
    minimum_minutes=OPTIMAL_MINUTES,
):
    """Return the longest qualifying low-impact interval.

    A moderate or high-impact interval is never relabelled
    as optimal merely because it is the least bad option.
    """

    if minimum_minutes <= 0:
        raise ValueError("Invalid minimum duration")

    candidates = [
        segment
        for segment in segments
        if segment["impact"] == "low"
        and segment["minutes"] >= minimum_minutes
    ]

    if not candidates:
        return None

    best = max(
        candidates,
        key=lambda segment: (
            segment["minutes"],
            -segment["max_score"],
        ),
    )

    selected = [
        sample
        for sample in samples
        if best["start"]
        <= sample["time"]
        <= best["end"]
    ]

    if not selected:
        return None

    worst_score = max(
        sample["score"]
        for sample in selected
    )

    return {
        "start": best["start"],
        "end": best["end"],
        "minutes": best["minutes"],
        "impact": "low",
        "max_score": worst_score,
        "moon_free": all(
            sample["altitude"] <= 0
            for sample in selected
        ),
    }


def assess_window(
    target_ra,
    target_dec,
    latitude,
    longitude,
    start,
    end,
    *,
    step_minutes=5,
):

    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError(
            "Timezone-aware datetimes required"
        )

    if end <= start:
        raise ValueError(
            "Invalid observation window"
        )

    if step_minutes <= 0:
        raise ValueError(
            "Invalid sampling interval"
        )

    if not math.isfinite(target_ra) or not 0 <= target_ra < 24:
        raise ValueError("Invalid target RA")

    if not math.isfinite(target_dec) or not -90 <= target_dec <= 90:
        raise ValueError("Invalid target declination")

    latitude, longitude = validate_site(
        latitude,
        longitude,
    )

    moments = []

    current = start

    step = timedelta(
        minutes=step_minutes
    )

    while current < end:

        moments.append(current)
        current += step

    moments.append(end)

    samples = []

    for moment in moments:

        state = moon_state(
            moment,
            latitude,
            longitude,
        )

        separation = angular_separation(
            target_ra,
            target_dec,
            state["ra"],
            state["dec"],
        )

        score = moonlight_score(
            state["illumination"],
            state["altitude"],
            separation,
        )

        samples.append({
            **state,
            "time": moment,
            "separation": separation,
            "score": score,
        })

    timeline = build_moon_timeline(samples)

    optimal = find_optimal_window(
        timeline,
        samples,
    )

    worst = max(
        samples,
        key=lambda sample: sample["score"],
    )

    midpoint = start + (end - start) / 2

    middle = moon_state(
        midpoint,
        latitude,
        longitude,
    )

    above_horizon = [
        sample for sample in samples
        if sample["altitude"] > 0
    ]

    high_samples = [
        sample for sample in samples
        if classify_impact(
            sample["score"]
        ) == "high"
    ]

    return {
        "impact": classify_impact(
            worst["score"]
        ),
        "score": worst["score"],
        "illumination": middle["illumination"],
        "phase": middle["phase"],
        "phase_angle": middle["phase_angle"],
        "max_altitude": max(
            sample["altitude"]
            for sample in samples
        ),
        "min_separation": min(
            sample["separation"]
            for sample in samples
        ),
        "above_horizon": bool(
            above_horizon
        ),
        "high_impact_samples": len(
            high_samples
        ),
        "sample_count": len(samples),
        "worst_time": worst["time"],
        "timeline": timeline,
        "optimal": optimal,
        "window_start": start,
        "window_end": end,
    }
