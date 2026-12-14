"""Persistence of "Spots": the places of one Site you can set a Dwarf down
(terrace, bottom of the garden...), each with its horizon - the height of
the trees and roofs all around, used by the altitude planner to find when
a target is really visible and from where.

Kept in its own spots.json next to sites.json (not inside it, so an older
version of the app still reads sites.json):

    [
      {"site": "Jardin", "name": "Terrasse", "horizon": [24.2, 23.0, ...]}
    ]

"horizon" holds 360 altitudes in degrees, one per degree of azimuth
(0=N, 90=E). It is imported from a .hrz file: "azimuth altitude" lines,
as written by N.I.N.A. and similar tools."""
from __future__ import annotations

import io
import json
import math
import re
import unicodedata
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

SPOTS_FILE = Path("spots.json")

# A device belongs to a Site when it is configured within this distance.
SITE_RADIUS_KM = 2.0


@dataclass
class SpotEntry:
    site: str
    name: str
    horizon: list[float]


def parse_hrz(text: str) -> list[float]:
    """360 altitudes from a .hrz text. Points may be sparse (linear
    interpolation, wrapping through North); "#" and ";" start a comment.
    Raises ValueError when nothing usable or a value is out of range."""
    points: dict[float, float] = {}
    for number, line in enumerate(text.lstrip("﻿").splitlines(), 1):
        line = line.split("#")[0].split(";")[0].strip()
        if not line:
            continue
        parts = line.replace("\t", " ").split()
        if len(parts) == 1:
            parts = parts[0].split(",")
        try:
            azimuth, altitude = (float(p.strip(",").replace(",", ".")) for p in parts[:2])
        except ValueError:
            raise ValueError(f"line {number}: {line!r}") from None
        if not (0 <= azimuth <= 360 and -90 <= altitude <= 90):
            raise ValueError(f"line {number}: {line!r}")
        points[azimuth % 360] = altitude
    if not points:
        raise ValueError("empty file")
    known = sorted(points.items())
    # one point before 0 and one after 360, so every degree sits between two
    known = [(known[-1][0] - 360, known[-1][1])] + known + [(known[0][0] + 360, known[0][1])]
    result, i = [], 0
    for azimuth in range(360):
        while known[i + 1][0] < azimuth:
            i += 1
        (a0, h0), (a1, h1) = known[i], known[i + 1]
        value = h1 if a1 == a0 else h0 + (h1 - h0) * (azimuth - a0) / (a1 - a0)
        result.append(round(value, 1))
    return result


def _file_name(name: str) -> str:
    """ASCII folder / file name for a spot ("Allée nord" -> "Allee_nord")."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_name).strip("_") or "spot"


def stellarium_landscape(spot: SpotEntry, description: str, latitude: float | None = None,
                         longitude: float | None = None, timezone: str = "") -> tuple[str, bytes]:
    """(file name, zip) of a Stellarium polygonal landscape: a folder holding
    landscape.ini and the .hrz horizon, the archive Stellarium installs from
    "Sky and viewing options > Landscape". The location is left out when the
    site has none."""
    folder = _file_name(spot.name)
    hrz = f"{folder.lower()}.hrz"

    def value(text: str) -> str:  # one ini line, no comment characters
        return " ".join(re.sub(r"[#;]", " ", text).split())

    lines = [
        "[landscape]",
        f"name = {value(spot.name)}",
        "author = Astro Dwarf Session",
        f"description = {value(description)}",
        "type = polygonal",
        f"polygonal_horizon_list = {hrz}",
        "polygonal_horizon_list_mode = azDeg_altDeg",
        "polygonal_angle_rotatez = 0.00001",
        "",
        "ground_color = .15,.45,.45",
        "minimal_brightness = 0.15",
    ]
    if latitude is not None and longitude is not None:
        lines += ["", "[location]", "planet = Earth",
                  f"latitude = {latitude:.4f}", f"longitude = {longitude:.4f}"]
        if timezone:
            lines.append(f"timezone = {value(timezone)}")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{folder}/landscape.ini", "\n".join(lines) + "\n")
        archive.writestr(f"{folder}/{hrz}",
                         "".join(f"{az} {alt:.1f}\n" for az, alt in enumerate(spot.horizon)))
    return f"stellarium_{folder}.zip", data.getvalue()


def horizon_at(horizon: list[float], azimuth: float) -> float:
    """Horizon altitude in any direction (interpolated between degrees)."""
    base = math.floor(azimuth)
    fraction = azimuth - base
    return horizon[base % 360] * (1 - fraction) + horizon[(base + 1) % 360] * fraction


def _read_entries() -> list[SpotEntry]:
    if not SPOTS_FILE.exists():
        return []
    try:
        raw = json.loads(SPOTS_FILE.read_text(encoding="utf-8"))
        return [SpotEntry(item["site"], item["name"], [float(v) for v in item["horizon"]])
                for item in raw if len(item.get("horizon") or []) == 360]
    except (json.JSONDecodeError, OSError, KeyError, TypeError, ValueError, AttributeError):
        return []


def _write_entries(entries: list[SpotEntry]) -> None:
    SPOTS_FILE.write_text(
        json.dumps([asdict(e) for e in entries], ensure_ascii=False), encoding="utf-8"
    )


def list_spot_entries(site: str | None = None) -> list[SpotEntry]:
    return [e for e in _read_entries() if site is None or e.site == site]


def save_spot_entry(entry: SpotEntry) -> bool:
    """Adds the spot, or replaces the one of the same name on the same
    site (a new capture). True when it replaced one."""
    entries = _read_entries()
    for i, e in enumerate(entries):
        if (e.site, e.name) == (entry.site, entry.name):
            entries[i] = entry
            _write_entries(entries)
            return True
    entries.append(entry)
    _write_entries(entries)
    return False


def remove_spot_entry(site: str, name: str) -> None:
    _write_entries([e for e in _read_entries() if (e.site, e.name) != (site, name)])


def rename_site_spots(old_site: str, new_site: str) -> None:
    entries = _read_entries()
    if old_site == new_site or not any(e.site == old_site for e in entries):
        return
    for e in entries:
        if e.site == old_site:
            e.site = new_site
    _write_entries(entries)


def spots_near(latitude: float, longitude: float) -> list[SpotEntry]:
    """Spots of the Sites located within SITE_RADIUS_KM of this position."""
    from site_registry import list_site_entries

    near = set()
    for site in list_site_entries():
        if site.latitude is None or site.longitude is None:
            continue
        north = (site.latitude - latitude) * 111.2
        east = (site.longitude - longitude) * 111.2 * math.cos(math.radians(latitude))
        if math.hypot(north, east) <= SITE_RADIUS_KM:
            near.add(site.name)
    return [e for e in _read_entries() if e.site in near]
