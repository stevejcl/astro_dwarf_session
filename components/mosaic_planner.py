"""The Wide mosaic planner inside the Dwarfium Lite page shell."""
from __future__ import annotations

import json
import re
import sys
from html import escape
from pathlib import Path
from urllib.parse import quote

from nicegui import ui

from components.i18n import AVAILABLE_LANGUAGES, get_language, set_language, t, use_language
from components.pwa import add_pwa_head_tags
from components.theme import apply_theme
from components.target_selector import build_target_selector

from components.observatory_shell import observatory_header

_BASE_DIR = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
ASSET = _BASE_DIR / "assets" / "mosaic_planner.html"
STATIC_KEY = re.compile(r"\[\[(\w+)\]\]")
JS_KEY = re.compile(r"\btr\('([a-z_]+)'")
# Some keys are chosen conditionally in JavaScript.
DYNAMIC_KEYS = ("connected", "disconnected", "choose_device", "no_devices",
                "decor_summary_start", "decor_summary_end")


def register_mosaic_planner() -> None:
    @ui.page("/mosaic-planner")
    def mosaic_planner(dwarf_uid: str = "", lang: str = "") -> None:
        # ?lang=fr in the link (Scope Archive, bookmarks, the old /...-fr links):
        # this page only, the installation language is left as it is
        language = use_language(lang)
        title = t("mosaic_title")
        add_pwa_head_tags()
        apply_theme()
        ui.page_title(f"{title} | Dwarfium Lite")
        ui.add_head_html(f'<script>document.documentElement.lang = {json.dumps(language)};</script>')

        from urllib.parse import urlencode
        from nicegui import context

        params = [
            (key, value)
            for key, value in context.client.request.query_params.multi_items()
            if key != "lang"
        ]

        page_url = "/mosaic-planner"

        if params:
            page_url += "?" + urlencode(params)

        with ui.column().classes("ads-page ads-shell-page w-full mx-auto gap-3 p-4"):
            observatory_header(
                "planning",
                dwarf_uid=dwarf_uid,
                page_url=page_url,
            )

            with ui.expansion(
                t("mosaic_title"),
                icon="search",
                value=False,
            ).classes("ads-target-selector-expansion w-full"):
                build_target_selector(
                    dwarf_uid=dwarf_uid,
                    current_page="mosaic",
                    query=dict(
                        context.client.request.query_params
                    ),
                )

            template = ASSET.read_text(encoding="utf-8")
            style, rest = template.split("</style>", 1)
            markup, script = rest.split("<script>", 1)
            script = script.removesuffix("</script>\n")
            ui.add_head_html(style + "</style>")
            html = STATIC_KEY.sub(lambda match: escape(t("mosaic_" + match[1])), markup)
            ui.html(html, sanitize=False).classes("w-full min-w-0")
            keys = set(JS_KEY.findall(script)).union(DYNAMIC_KEYS)
            config = json.dumps({
                "lang": language,
                "dwarfUid": dwarf_uid,
                "messages": {key: t("mosaic_" + key) for key in sorted(keys)},
            })

            async def initialize() -> None:
                # Each NiceGUI client mounts its own DOM. A socket reconnect
                # should keep the current form and its existing listeners.
                await ui.run_javascript(f"""
                    (() => {{
                        const panel = document.querySelector('.mosaic-planner');
                        if (!panel || panel.dataset.mosaicReady) return;
                        panel.dataset.mosaicReady = 'true';
                        const config = {config};
                        {script}

                    }})();
                """)

            ui.context.client.on_connect(initialize)
