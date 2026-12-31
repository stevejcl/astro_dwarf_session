
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Request
from nicegui import ui

from components.i18n import use_language, t
from components.astronomy_catalogue import load_ads_catalogue, normalize_id
from components.observation_planner import catalogue_size_arcmin
from components.observatory_shell import observatory_header
from components.pwa import add_pwa_head_tags
from components.theme import apply_theme
from components.observation_planner import build_observation_planner
from components.target_selector import (
    TARGETS,
    build_target_selector,
    target_text,
)


BASE_DIR = (
    Path(sys._MEIPASS)
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)

ASSET = BASE_DIR / "plan_target.html"


def _read_planner():
    """Load and scope the original standalone planner."""

    source = ASSET.read_text(encoding="utf-8")

    css = source.split(
        "<style>", 1
    )[1].split("</style>", 1)[0]

    body = source.split(
        "<body>", 1
    )[1].split("</body>", 1)[0]

    markup, script = body.split("<script>", 1)
    script = script.split("</script>", 1)[0]

    # Scope the original standalone CSS.
    # Prevent its generic selectors from modifying NiceGUI.

    rules = []

    for match in re.finditer(
        r"([^{}]+)\{([^{}]*)\}",
        css,
    ):
        selectors, declarations = match.groups()

        scoped = []

        for selector in selectors.split(","):
            selector = selector.strip()

            if selector in (":root", "body"):
                scoped.append(".ads-target-planner")
            else:
                scoped.append(
                    ".ads-target-planner " + selector
                )

        rules.append(
            ", ".join(scoped)
            + " {"
            + declarations
            + "}"
        )

    return "\n".join(rules), markup, script


def capture_target_metadata(identifier, ra, dec, catalogue, curated):
    """Attach metadata without replacing coordinates of the selected target.

    Accept exact shared coordinates, or the exact known curated coordinates
    for the same identifier when the shared centre is within 0.5 degrees.
    The latter is a metadata-only compatibility guard, not a slew tolerance.
    """
    identifier = normalize_id(identifier)
    if not identifier or not (math.isfinite(ra) and math.isfinite(dec)):
        return None
    if not (0 <= ra < 24 and -90 <= dec <= 90):
        return None
    entry = catalogue.get(identifier)
    if not entry:
        return None
    shared_ra, shared_dec = float(entry['ra']), float(entry['dec'])
    if not (math.isfinite(shared_ra) and math.isfinite(shared_dec)
            and 0 <= shared_ra < 24 and -90 <= shared_dec <= 90):
        return None

    def exact(a):
        return abs(float(a['ra']) - ra) <= 1e-8 and abs(float(a['dec']) - dec) <= 1e-8

    if not exact(entry):
        legacy = next((v for k, v in curated.items() if normalize_id(k) == identifier), None)
        if legacy is None or not exact(legacy):
            return None
        # Spherical angular distance, including RA wrap and declination.
        d1, d2 = math.radians(dec), math.radians(shared_dec)
        dra = math.radians((ra - shared_ra) * 15)
        h = math.sin((d1-d2)/2)**2 + math.cos(d1)*math.cos(d2)*math.sin(dra/2)**2
        separation = math.degrees(2 * math.asin(math.sqrt(max(0.0, min(1.0, h)))))
        if separation > 0.5:
            return None
    return {'id': identifier, 'ra': ra, 'dec': dec,
            'type': entry['capture_type'], 'size': catalogue_size_arcmin(entry.get('size'))}


def register_plan_target() -> None:

    @ui.page("/plan-target")
    def plan_target_page(request: Request) -> None:

        language = use_language(
            request.query_params.get("lang")
        )

        planner_language = (
            language if language in ("en", "fr", "nl") else "en"
        )

        titles = {
            "en": "Plan targets",
            "fr": "Planifier les cibles",
            "nl": "Objecten plannen",
        }

        title = titles.get(
            language, titles["en"]
        )

        dwarf_uid = request.query_params.get(
            "dwarf_uid", ""
        )

        # Preserve all original Scope Archive parameters.
        # Only remove the explicit language override
        # when switching the application language.

        query = urlencode([
            (key, value)
            for key, value
            in request.query_params.multi_items()
            if key != "lang"
        ])

        page_url = "/plan-target"

        if query:
            page_url += "?" + query

        add_pwa_head_tags()
        apply_theme()

        ui.page_title(
            f"{title} | Dwarfium Lite"
        )

        with ui.column().classes(
            "ads-page ads-shell-page ads-target-page "
            "w-full mx-auto gap-3 p-4"
        ):
            observatory_header(
                "planning",
                dwarf_uid=dwarf_uid,
                page_url=page_url,
            )

            with ui.expansion(
                {
                    "en": "What can I photograph tonight?",
                    "nl": "Wat kan ik vannacht fotograferen?",
                    "fr": "Que puis-je photographier cette nuit ?",
                }.get(language, "What can I photograph tonight?"),
                icon="auto_awesome",
                value=not bool(
                    request.query_params.get("ra")
                    or request.query_params.get("targets")
                ),
            ).classes("ads-smart-expansion w-full"):
                build_observation_planner(
                    dwarf_uid=dwarf_uid,
                    initial_site=request.query_params.get("site", ""),
                )

            build_target_selector(
                dwarf_uid=dwarf_uid,
                current_page="target",
                query=dict(request.query_params),
            )

            has_target = bool(
                request.query_params.get("targets")
                or (
                    request.query_params.get("ra") is not None
                    and request.query_params.get("dec") is not None
                )
            )

            if not has_target:
                ui.label(
                    target_text("empty")
                ).classes("ads-target-empty")
                return

            if not ASSET.is_file():
                ui.label(
                    t("plan_target_asset_missing")
                ).classes("text-negative")
                return

            capture_metadata = None
            if not request.query_params.get('targets') and request.query_params.get('id'):
                try:
                    capture_metadata = capture_target_metadata(
                        request.query_params['id'],
                        float(request.query_params['ra']),
                        float(request.query_params['dec']),
                        load_ads_catalogue(), TARGETS,
                    )
                except (KeyError, ValueError, TypeError, OSError):
                    pass  # Existing planner remains usable without optional metadata.

            css, markup, script = _read_planner()

            ui.add_css(css)

            with ui.element("div").classes(
                "ads-target-planner w-full"
            ):
                ui.html(
                    markup,
                    sanitize=False,
                ).classes("w-full min-w-0")

        async def initialize() -> None:

            await ui.run_javascript(f"""
                (() => {{
                    const root = document.querySelector(
                        '.ads-target-planner'
                    );

                    if (!root || root.dataset.targetReady) return;

                    root.dataset.targetReady = 'true';

                    window.PT_LANG = {json.dumps(planner_language)};
                    window.PT_ADS_TARGET = {json.dumps(capture_metadata)};

                    {script}
                }})();
            """)

        ui.context.client.on_connect(initialize)
