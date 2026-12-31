
"""Local astronomical reference images and attribution."""

from __future__ import annotations

import base64
import json
import sys
import re

from pathlib import Path
from functools import lru_cache
from urllib.parse import urlparse


def image_directory() -> Path:

    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "assets" / "targets"

    return Path(__file__).resolve().parent.parent / "assets" / "targets"


def target_filename(target_id: str) -> str:

    return re.sub(
        r"[^a-zA-Z0-9_-]",
        "",
        target_id,
    ).lower() + ".jpg"


@lru_cache(maxsize=64)
def target_thumbnail(target_id: str) -> str | None:

    path = image_directory() / target_filename(target_id)

    if not path.is_file():
        return None

    data = base64.b64encode(
        path.read_bytes()
    ).decode("ascii")

    return "data:image/jpeg;base64," + data


@lru_cache(maxsize=1)
def all_credits() -> dict:

    path = image_directory() / "credits.json"

    if not path.is_file():
        return {}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def target_credit(target_id: str) -> dict:

    return all_credits().get(target_id, {})



def registered_target_image_key(target_id: str) -> str | None:
    # Only catalogued numeric IDs with an explicitly attributed local image.
    from components.astronomy_catalogue import normalize_id
    key = normalize_id(target_id)
    if not re.fullmatch(r'(?:M|NGC|IC|HIP|C|B|CR|MEL|UGC|H)[0-9]+[A-Z]?', key):
        return None
    credit = all_credits().get(key)
    if not isinstance(credit, dict):
        return None
    if not all(isinstance(credit.get(field), str) and credit[field].strip()
               for field in ('author', 'license', 'source')):
        return None
    def web_url(value):
        if not isinstance(value, str):
            return False
        try:
            parts = urlparse(value)
            return parts.scheme in ('https', 'http') and bool(parts.hostname)
        except ValueError:
            return False
    if not web_url(credit['source']):
        return None
    if credit.get('license_url') and not web_url(credit['license_url']):
        return None
    path = image_directory() / target_filename(key)
    if not path.is_file():
        return None
    # Avoid sending a huge or non-JPEG file in a data URL.
    try:
        if not 0 < path.stat().st_size <= 2 * 1024 * 1024:
            return None
        with path.open('rb') as stream:
            if stream.read(3) != b'\xff\xd8\xff':
                return None
    except OSError:
        return None
    return key
