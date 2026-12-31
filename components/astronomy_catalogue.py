"""ADS adapter for the existing shared Dwarfium DSO catalogue.

The existing dso_catalog module remains responsible for source
selection, coordinate parsing and personal catalogue entries.

This adapter provides normalized identifiers, curated labels,
metadata, search, pagination and capture classifications.

No second astronomical catalogue is maintained.
Catalogue loading is performed on demand.
"""

from __future__ import annotations

import math
import re
import sys
import unicodedata

from pathlib import Path
from collections import defaultdict

from components import dso_catalog


RECOMMENDED_IDS = (
    "M31",
    "M42",
    "M45",
    "M33",
    "M51",
    "M81",
    "M82",
    "M27",
    "M57",
    "M13",
    "NGC7000",
    "NGC2237",
)


_BASE_DIR = (
    Path(sys._MEIPASS)
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)

THUMBNAIL_DIR = _BASE_DIR / "assets" / "targets"


def normalize_id(value):
    """Normalize known astronomical identifiers.

    Examples:
        M 081    -> M81
        NGC 7000 -> NGC7000
        NGC_7000 -> NGC7000
        NGC-7000 -> NGC7000
        IC 0434  -> IC434

    Preserve arbitrary personal object names.
    """

    text = str(value or "").strip()

    match = re.fullmatch(
        r"(M|NGC|IC|HIP|C|B|CR|MEL|UGC|H)"
        r"[\s_-]*0*(\d+)([A-Za-z]?)",
        text,
        flags=re.I,
    )

    if match:

        prefix, number, suffix = match.groups()

        return (
            prefix.upper()
            + str(int(number))
            + suffix.upper()
        )

    return text


def normalize_curated(curated=None):
    """Normalize curated identifiers without mutating input.

    Original TARGETS keys remain unchanged in target_selector.
    """

    if curated is None:
        return {}

    result = {}

    for original_id, entry in curated.items():

        identifier = normalize_id(original_id)

        if not identifier:
            raise ValueError("Empty curated identifier")

        if identifier in result:

            raise ValueError(
                "Duplicate normalized curated identifier: "
                + identifier
            )

        result[identifier] = dict(entry)

    return result


def search_key(value):
    """Accent-insensitive and case-insensitive search key."""

    text = unicodedata.normalize(
        "NFKD",
        str(value or ""),
    )

    text = "".join(
        character
        for character in text
        if not unicodedata.combining(character)
    )

    return re.sub(
        r"[^a-z0-9]+",
        "",
        text.casefold(),
    )


def aliases_of(entry):
    """Read aliases from the existing catalogue schema."""

    raw = entry.get("alternateNames")

    if isinstance(raw, (tuple, list)):

        names = list(raw)

    elif raw:

        names = str(raw).split(",")

    else:

        names = []

    # Preserve the original user's designation if the
    # official loader merged a personal object.

    if entry.get("_userDesignation"):

        names.append(
            entry["_userDesignation"]
        )

    return tuple(
        dict.fromkeys(
            str(name).strip()
            for name in names
            if name is not None
            and str(name).strip()
        )
    )


def finite_number(value):
    """Return a finite numeric value or None."""

    if value is None or value == "":
        return None

    if isinstance(value, bool):
        return None

    try:

        number = float(value)

    except (ValueError, TypeError, OverflowError):

        return None

    return number if math.isfinite(number) else None


def classify(entry):
    """Map shared catalogue types to ADS capture categories.

    Unknown and ambiguous objects remain conservative.
    Generic nebulae are not automatically treated as
    emission nebulae.
    """

    object_type = str(
        entry.get("type") or ""
    ).strip().casefold()

    if object_type in ("galaxy", "galaxy pair"):

        return "galaxy"

    if object_type == "planetary nebula":

        return "planetary"

    if object_type == "reflection nebula":

        return "reflection"

    if object_type in (
        "hii ionized region",
        "emission nebula",
    ):

        return "emission"

    if object_type == "dark nebula":

        return "dark_nebula"

    if object_type == "supernova remnant":

        return "supernova_remnant"

    if object_type == "open cluster":

        return "open_cluster"

    if object_type == "globular cluster":

        return "globular"

    if object_type == "star cluster + nebula":

        return "mixed_nebula"

    if object_type == "nebula":

        return "nebula"

    if object_type in (
        "star",
        "variable star",
        "association of stars",
    ):

        return "star"

    return "unknown"


def thumbnail_for(identifier):
    """Return a known local thumbnail filename or None.

    Only existing recommended images are recognized.
    Personal object names are never interpreted as paths.
    """

    identifier = normalize_id(identifier)

    if identifier not in RECOMMENDED_IDS:

        return None

    filename = identifier.lower() + ".jpg"

    if (THUMBNAIL_DIR / filename).is_file():

        return filename

    return None


def _adapt_entry(entry, curated):
    """Internal adapter using normalized curated keys."""

    if not isinstance(entry, dict):

        return None

    designation = str(
        entry.get("designation") or ""
    ).strip()

    if not designation:

        return None

    identifier = normalize_id(designation)

    # Reuse the official coordinate parsers.
    # Explicit invalid numeric coordinates are rejected.

    try:

        if "ra_hours" in entry:

            ra = finite_number(
                entry["ra_hours"]
            )

        else:

            ra = finite_number(
                dso_catalog.parse_ra_hours(
                    entry.get("ra")
                )
            )

        if "dec_deg" in entry:

            dec = finite_number(
                entry["dec_deg"]
            )

        else:

            dec = finite_number(
                dso_catalog.parse_dec_degrees(
                    entry.get("dec")
                )
            )

    except (ValueError, TypeError, OverflowError):

        return None

    if (
        ra is None
        or dec is None
        or not 0 <= ra < 24
        or not -90 <= dec <= 90
    ):

        return None

    aliases = aliases_of(entry)

    name = (
        dso_catalog.short_name(entry)
        or designation
    )

    prefix = designation + " - "

    if name.startswith(prefix):

        name = name[len(prefix):].strip()

    local = curated.get(identifier, {})

    names = {
        language: local.get(language) or name
        for language in ("en", "nl", "fr")
    }

    return {
        "id": identifier,
        "designation": designation,

        "en": names["en"],
        "nl": names["nl"],
        "fr": names["fr"],

        "ra": ra,
        "dec": dec,

        "aliases": aliases,

        "type": entry.get("type") or "",
        "category": entry.get("typeCategory") or "other",
        "capture_type": classify(entry),

        "catalogue": entry.get("catalogue") or "",
        "object_number": entry.get("objectNumber"),

        "magnitude": finite_number(
            entry.get("magnitude")
        ),

        "size": entry.get("size") or "",

        "constellation": entry.get(
            "constellation"
        ) or "",

        "recommended": identifier in RECOMMENDED_IDS,

        "thumbnail": thumbnail_for(identifier),

        "personal": bool(
            entry.get("_addOn", False)
        ),
    }


def adapt_entry(entry, curated=None):
    """Convert one shared catalogue record to ADS format."""

    return _adapt_entry(
        entry,
        normalize_curated(curated),
    )


def adapt_catalogue(entries, curated=None):
    """Adapt records without changing the source objects.

    Normalize curated identifiers once, not for every
    astronomical record.

    Duplicate normalized identifiers are not silently
    allowed to overwrite each other.
    """

    normalized_curated = normalize_curated(curated)

    result = {}

    for raw in entries:

        entry = _adapt_entry(
            raw,
            normalized_curated,
        )

        if entry is None:

            continue

        identifier = entry["id"]

        if identifier in result:

            raise ValueError(
                "Duplicate ADS catalogue identifier: "
                + identifier
            )

        result[identifier] = entry

    return result


def load_ads_catalogue(
    *,
    curated=None,
    force_reload=False,
):
    """Load the shared catalogue through Steve's loader.

    The official loader may perform its own existing
    personal-catalogue migration when necessary.
    """

    entries = dso_catalog.load_catalog(
        force_reload=force_reload
    )

    return adapt_catalogue(entries, curated)


def recommended_catalogue(catalogue):
    """Return only the curated beginner collection."""

    return {
        identifier: catalogue[identifier]
        for identifier in RECOMMENDED_IDS
        if identifier in catalogue
    }


def build_alias_index(catalogue):
    """Build a many-to-many alias index.

    Shared nicknames are not assumed to be unique.
    """

    index = defaultdict(set)

    for identifier, entry in catalogue.items():

        names = (
            identifier,
            entry["designation"],
            entry["en"],
            entry["nl"],
            entry["fr"],
            *entry["aliases"],
        )

        for name in names:

            for key in (
                search_key(name),
                search_key(normalize_id(name)),
            ):

                if key:

                    index[key].add(identifier)

    return {
        key: tuple(sorted(values))
        for key, values in index.items()
    }


def resolve_object(catalogue, value):
    """Resolve an exact identifier or unambiguous alias."""

    identifier = normalize_id(value)

    if identifier in catalogue:

        return catalogue[identifier]

    key = search_key(identifier)

    if not key:

        return None

    matches = build_alias_index(catalogue).get(
        key, ()
    )

    if len(matches) != 1:

        return None

    return catalogue[matches[0]]


def search_catalogue(
    catalogue,
    query="",
    *,
    category=None,
    recommended_only=False,
    limit=30,
    offset=0,
):
    """Search by identifier, object name and alias.

    Results are ranked before pagination.
    """

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or not 1 <= limit <= 200
    ):

        raise ValueError("Invalid page size")

    if (
        not isinstance(offset, int)
        or isinstance(offset, bool)
        or offset < 0
    ):

        raise ValueError("Invalid page offset")

    text = search_key(query)

    normalized_query = normalize_id(query)

    normalized_text = search_key(
        normalized_query
    )

    matches = []

    for identifier, entry in catalogue.items():

        if recommended_only and not entry["recommended"]:

            continue

        if (
            category
            and category != "all"
            and entry["category"] != category
        ):

            continue

        keys = [
            search_key(identifier),
            search_key(entry["designation"]),
            search_key(entry["en"]),
            search_key(entry["nl"]),
            search_key(entry["fr"]),

            *[
                search_key(alias)
                for alias in entry["aliases"]
            ],

            *[
                search_key(normalize_id(alias))
                for alias in entry["aliases"]
            ],
        ]

        if not text:

            score = 3

        elif identifier == normalized_query:

            score = 0

        elif text in keys or normalized_text in keys:

            score = 1

        elif any(
            key.startswith(text)
            or key.startswith(normalized_text)
            for key in keys
        ):

            score = 2

        elif any(
            text in key
            or normalized_text in key
            for key in keys
        ):

            score = 3

        else:

            continue

        matches.append(
            (score, identifier, entry)
        )

    matches.sort(
        key=lambda item: (
            item[0],
            not item[2]["recommended"],
            item[1].casefold(),
        )
    )

    return {
        "total": len(matches),

        "offset": offset,

        "limit": limit,

        "items": [
            item[2]
            for item in matches[offset:offset + limit]
        ],
    }
