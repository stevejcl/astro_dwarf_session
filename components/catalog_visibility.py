"""How long each catalog object is visible tonight, from each spot (user-
requested Dec 2026: filter "Pick from catalog" by spot, on the time a
target can be shot rather than on its highest altitude).

night_tracks() computes once, per object, its altitude and azimuth at
each dark step of the night; visibility() then gives, for a minimum
altitude and a spot's horizon (spot_registry.py, 360 altitudes, 0 = N),
the longest continuous run above both - cheap enough (a few tenths of a
second for ~900 objects and a few spots) to redo whenever the spot or the
minimum altitude changes."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from components.sky_altitude import (DARKNESS_LEVELS, _altitude_deg, _azimuth_deg, _julian_date,
                                     _local_sidereal_deg, sun_radec, to_utc)

STEP_MINUTES = 10


@dataclass
class NightTracks:
    times: list[datetime]               # dark steps of the night (local, naive)
    alt: list[list[float]]              # per object, per step
    az: list[list[int]]                 # per object, per step (whole degrees, 0-359)
    step_minutes: int = STEP_MINUTES


@dataclass
class Visibility:
    minutes: int = 0                    # longest continuous run
    start: datetime | None = None
    end: datetime | None = None
    total: int = 0                      # all the runs together


def night_tracks(entries: list[dict], latitude: float, longitude: float, night_of: datetime,
                 *, darkness: str = "astronomical", tz: tzinfo | None = None,
                 step_minutes: int = STEP_MINUTES) -> NightTracks:
    """The dark steps from 12:00 on night_of's date to 12:00 the next day
    (as dso_catalog.max_dark_altitudes) and each entry's position there."""
    sun_limit = DARKNESS_LEVELS.get(darkness, DARKNESS_LEVELS["astronomical"])
    start = night_of.replace(hour=12, minute=0, second=0, microsecond=0)
    times, lsts = [], []
    for i in range((24 * 60) // step_minutes + 1):
        local = start + timedelta(minutes=i * step_minutes)
        jd = _julian_date(to_utc(local, tz))
        lst = _local_sidereal_deg(jd, longitude)
        sra, sdec, _ = sun_radec(jd)
        if _altitude_deg(sra, sdec, lst, latitude) <= sun_limit:
            times.append(local)
            lsts.append(lst)
    alt, az = [], []
    for entry in entries:
        ra_deg = float(entry["ra_hours"]) * 15.0
        dec = float(entry["dec_deg"])
        alt.append([_altitude_deg(ra_deg, dec, lst, latitude) for lst in lsts])
        az.append([int(_azimuth_deg(ra_deg, dec, lst, latitude)) % 360 for lst in lsts])
    return NightTracks(times, alt, az, step_minutes)


def visibility(tracks: NightTracks, index: int, min_altitude: float,
               horizon: list[float] | None = None) -> Visibility:
    """Longest run of consecutive dark steps where object `index` is above
    min_altitude and the horizon (None: min_altitude alone). A gap in the
    dark steps (a second dark stretch) breaks a run."""
    step = timedelta(minutes=tracks.step_minutes)
    best = Visibility()
    run_start = previous = None
    count = total = 0
    times = tracks.times
    for i, (a, z) in enumerate(zip(tracks.alt[index], tracks.az[index])):
        ok = a >= min_altitude and (horizon is None or a >= horizon[z])
        if ok and run_start is not None and times[i] - previous == step:
            count += 1
        elif ok:
            run_start, count = times[i], 1
        else:
            run_start, count = None, 0
        if ok:
            previous = times[i]
            total += 1
            if count * tracks.step_minutes > best.minutes:
                best = Visibility(count * tracks.step_minutes, run_start, times[i] + step)
    best.total = total * tracks.step_minutes
    return best


def best_spot(tracks: NightTracks, index: int, min_altitude: float,
              spots: list) -> tuple[object | None, Visibility]:
    """(spot, visibility) of the spot with the longest run, then the
    longest total; (None, empty) when there are no spots."""
    found, best = None, Visibility()
    for spot in spots:
        vis = visibility(tracks, index, min_altitude, spot.horizon)
        if found is None or (vis.minutes, vis.total) > (best.minutes, best.total):
            found, best = spot, vis
    return found, best
